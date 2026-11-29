"""故障注入开关：把老师给的 9 个场景里能在这套代码上做的几个，做成运行时参数。

为什么做在应用层，而不是 iptables / tc：
  1. 可重复——同样的参数跑十次，十次结果一样，录屏不会翻车。
  2. 不需要管理员权限、不碰系统时间（实验里"改系统时间"最容易把机器搞坏）。
  3. 参数和代码在同一个仓库里，老师问"你怎么注入的"可以当场打开这个文件。
  代价必须主动说：这不是真的网络分区。B 那边用 docker pause 做一次交叉验证，
  结论一致即可（报告里写成"应用层注入为主、容器级注入做交叉验证"）。

参数一览（全部走 POST /admin/config，不新增路由）：

  生效在【接收侧】（内部接口收到请求时先挂住）：
    delay         每个内部请求先等几秒再处理（模拟网络延迟）
    jitter        延迟的上下浮动幅度。delay=10 jitter=10 → 实际 0~20 秒随机，
                  两条消息的处理顺序就可能反过来 —— 这就是"乱序到达"
    pause         固定挂起几秒（模拟进程卡死：还活着，但不响应）

  生效在【发送侧】（消息出门前后动手脚）：
    dup           同一条内部消息重复发几次。配合 msg_id 去重表，重复到达只生效一次
    drop          按概率丢掉推送（模拟分区 / 丢包）

  只影响时间戳，不影响任何判定：
    clock_offset  逻辑时钟偏移（秒）。写进 WAL 的 ts 会偏，但判新旧只用版本向量 ——
                  这正是"为什么不能用物理时钟"那一问的现场证据（对比见 lww_vs_vv.py）

为什么延迟/卡死必须做在接收侧：
  如果在发送侧 sleep 再发请求，客户端的 timeout 是"发出去之后才开始计时"，
  注入的延迟根本不在超时窗口里 —— 延迟 60 秒也永远不会超时，演示就假了。
  做在接收侧，请求是"发出去了一直没回"，timeout 才会真的触发，这才像真实网络。

一个容易踩的坑：
  delay 大于 push_timeout 时，所有复制都会超时 → 写入返回 503。
  那不是系统坏了，是我们自己没等够。演示前先把 push_timeout 调到 15。
  更要记住：超时不等于对方没写进去 —— 它可能在你返回失败之后才处理完。
  这正是 msg_id 去重存在的理由（客户端重试不能把同一件加两次）。
"""

import random
import threading

CONFIG = {
    "delay": 0.0,
    "jitter": 0.0,
    "dup": 1,
    "drop": 0.0,
    "pause": 0.0,
    "clock_offset": 0.0,
}

# 默认值。reset 时恢复到这一份，避免上一场实验的 delay 留到下一场。
DEFAULTS = dict(CONFIG)

# 每个参数的合法区间。故意收窄：注入 300 秒延迟不说明问题，只会让你以为程序卡死。
_RULES = {
    "delay": (0.0, 60.0),
    "jitter": (0.0, 60.0),
    "dup": (1, 5),
    "drop": (0.0, 1.0),
    "pause": (0.0, 60.0),
    "clock_offset": (-3600.0, 3600.0),
}

_lock = threading.Lock()


def update(body):
    """按请求体更新注入参数，返回实际改动的项。

    只认自己认识的键，w / r / push_timeout 归 quorum 那套管，这里不碰。
    值非法时抛 ValueError，由接口层翻译成 400 —— 不静默纠正，
    否则"我明明设了 10 秒"却跑了 0 秒，最浪费时间。
    """
    changed = {}
    for key, (lo, hi) in _RULES.items():
        if key not in body:
            continue
        try:
            v = float(body[key])
        except (TypeError, ValueError):
            raise ValueError(f"{key} 必须是数字")
        if not lo <= v <= hi:
            raise ValueError(f"{key} 必须在 {lo}..{hi} 之间")
        if key == "dup":
            v = int(v)
        with _lock:
            CONFIG[key] = v
        changed[key] = v
    return changed


def reset():
    with _lock:
        CONFIG.update(DEFAULTS)


def snapshot():
    with _lock:
        return dict(CONFIG)


def is_active():
    """有没有开着任何一个注入项。证据图里用来标"本次是在故障条件下拍的"。"""
    c = snapshot()
    return any(c[k] != DEFAULTS[k] for k in DEFAULTS)


def delay_seconds():
    """这次请求要等多久。基础延迟 ± 抖动，最小 0。"""
    with _lock:
        base, jit = CONFIG["delay"], CONFIG["jitter"]
    if base <= 0 and jit <= 0:
        return 0.0
    return max(0.0, base + random.uniform(-jit, jit))


def dup_times():
    with _lock:
        return max(1, int(CONFIG["dup"]))


def should_drop():
    with _lock:
        p = CONFIG["drop"]
    return p > 0 and random.random() < p


def pause_seconds():
    with _lock:
        return CONFIG["pause"]


def clock_offset():
    with _lock:
        return CONFIG["clock_offset"]
