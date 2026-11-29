"""msg_id 去重表：同一条请求重复到达时只生效一次。

为什么必须有这张表：
  三种情况都会让同一条加购请求到达多次——
    1. 客户端超时后重试（它不知道第一次到底成没成）
    2. Step 5 里 W 不达标返回 503，但本地其实已经写了，客户端一重试就加两遍
    3. 实验 2 要求"同一条消息重发 3 次"
  没有这张表，"加购 1 件"会变成 3 件。这也是老师第 9 个问题的答案。

为什么内存表还要靠日志重建：
  内存表只能挡住运行期的重发。节点重启后内存清空，客户端再重试一次就重复了。
  所以日志里每条记录都带 msg_id，启动重放时顺手把表重建起来——
  "重启后重试也不会重复加"这句话才站得住。

容量：
  演示规模给 5000 条上限，先进先出淘汰。真实系统用带 TTL 的 KV（如 Redis SETNX + EXPIRE），
  因为 msg_id 只需要在"客户端可能重试的时间窗"内被记住，不需要永久保存。
"""

import threading
import time
from collections import OrderedDict

CAPACITY = 5000

_seen = OrderedDict()          # msg_id -> {"uid":..., "ts":...}
_lock = threading.Lock()


def is_dup(msg_id):
    """这个 msg_id 之前处理过吗。"""
    if not msg_id:
        return False
    with _lock:
        return msg_id in _seen


def remember(msg_id, uid=""):
    """记下这个 msg_id。超过容量就丢掉最早的一条。"""
    if not msg_id:
        return
    with _lock:
        _seen[msg_id] = {"uid": uid, "ts": time.time()}
        _seen.move_to_end(msg_id)
        while len(_seen) > CAPACITY:
            _seen.popitem(last=False)


def size():
    with _lock:
        return len(_seen)


def snapshot(limit=20):
    """最近记住的若干条，给 /debug/seen 看。倒序，最新的在前。"""
    with _lock:
        items = list(_seen.items())[-limit:]
    return {k: v for k, v in reversed(items)}


def clear():
    with _lock:
        _seen.clear()


def should_skip(msg_id):
    """读修复推过来的消息不进表。

    修复是幂等的全量推，每次都带新生成的 msg_id，
    记进表只会把有用的条目挤出去。
    """
    return (not msg_id) or str(msg_id).startswith("repair-")
