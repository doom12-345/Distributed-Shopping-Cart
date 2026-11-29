"""副本迁移（bootstrap）：新副本从在线副本分批拉取全量数据。

它解决的是实验 5 那个问题：新节点只搬了一半就死了，怎么办。

三条设计决定，每一条都对应一种失败：

1. 开始之前先落一条 begin 记录
   如果不落，"搬了一半就死"和"从来没搬过"在磁盘上长得一模一样。
   重启后就分不清自己是空的新节点还是半截的旧节点，
   于是会拿空数据对外服务 —— 这是实验 5 真正要防的事故。

2. 每个 key 单独落盘，不攒批
   攒批能快一点，但死的时候整批作废。单 key 落盘的代价是 I/O 多一些，
   换来的是"重启后一条都不用重拉"。

3. ready 与迁移状态绑定
   迁移中 ready=false。重启后如果发现有 begin 没有 end，也是 false。
   活着不等于准备好，这两个必须分开报。

断点续传不需要额外文件：重放日志时把已迁的 uid 收集起来，
下一次启动就从"全部 uid 减去已迁"开始，天然续传。
"""

import threading
import time

import replica
import state
from model import merge_cart, new_cart, total

_guard = threading.Lock()


def is_ready():
    """能不能对外承诺"我这份数据是完整的"。

    空闲且没有半截迁移才算准备好。正常节点从来没有迁移记录，
    dirty 一直是 False，所以这个函数对它们恒为真，不影响别的实验。
    """
    m = state.MIGRATION
    return not m["active"] and not m["dirty"]


def progress():
    """迁移进度。演示和取证都读这个，不读日志。

    total 为 0 表示"还没读到源端的 key 列表"。这时 remaining 返回 None 而不是 0，
    否则界面上会显示"还剩 0 个"，看着像搬完了，实际是压根没开始。
    """
    m = state.MIGRATION
    remaining = None if not m["total"] else max(m["total"] - len(m["done"]), 0)
    return {
        "node": state.NODE_ID,
        "active": m["active"],
        "dirty": m["dirty"],
        "finished": m["finished"],
        "ready": is_ready(),
        "source": m["source"],
        "total": m["total"] or None,
        "done": len(m["done"]),
        "remaining": remaining,
        "keys_local": len(state.STORE),
    }


def _current_generation():
    return state.MIGRATION.get("generation", 0)


def start(source=None, batch=2, delay=0.0):
    """开始或继续迁移。返回 (是否启动, 原因)。

    source 为空时自动挑一个在线副本。batch 是每批几个 key，
    delay 是每批之间的停顿，用来把"搬了一半"这个窗口撑开——
    不撑开的话本地三进程几毫秒就搬完了，根本来不及杀。
    """
    if source is None:
        candidates = [n for n in replica.others() if n]
        if not candidates:
            return False, "没有可用的源副本"
        source = candidates[0]

    with _guard:
        if state.MIGRATION["active"]:
            return False, "已经在迁移中"
        state.MIGRATION["active"] = True
        state.MIGRATION["source"] = source

    # 先落 begin 再干活。顺序反了这个功能就没有意义了。
    state.wal_append(
        {
            "op": "migrate_begin",
            "source": source,
            "ts": state.now(),
        }
    )
    state.MIGRATION["dirty"] = True
    state.MIGRATION["finished"] = False
    state.log("MIGRATE", f"开始从 {source} 迁移，每批 {batch} 个，批间停顿 {delay}s")

    threading.Thread(
        target=_run, args=(source, batch, delay, _current_generation()), daemon=True
    ).start()
    return True, ""


def _run(source, batch, delay, generation):
    """迁移主循环。跑在后台线程里，所以接口能立刻返回，也才能在中途杀进程。

    generation 是启动时的状态代号；期间若有人调用 /admin/reset，代号会变，
    本线程立即退出，不再往刚清空的 WAL 里写迁移记录。
    """
    try:
        if generation != _current_generation():
            state.log("MIGRATE", "迁移已被 reset 取消，线程退出")
            return
        keys = replica.fetch_keys(source)
        if keys is None:
            state.log("MIGRATE", f"拉取 {source} 的 key 列表失败，迁移未开始")
            state.MIGRATION["dirty"] = True
            return

        state.MIGRATION["total"] = len(keys)
        # 目标数量也落一条。不落的话重启后只能显示"已迁 3 个，目标未知"，
        # 看起来像进度算不出来。这不是关键路径，但答辩时会被问。
        state.wal_append({"op": "migrate_plan", "total": len(keys), "ts": state.now()})
        done = state.MIGRATION["done"]
        remain = [u for u in keys if u not in done]
        state.log(
            "MIGRATE",
            f"源 {source} 共 {len(keys)} 个 key，已迁 {len(done)} 个，本次要拉 {len(remain)} 个",
        )

        for i in range(0, len(remain), batch):
            chunk = remain[i : i + batch]
            for uid in chunk:
                if generation != _current_generation():
                    state.log("MIGRATE", "迁移已被 reset 取消，线程退出")
                    return
                data = replica.fetch_from(source, uid)
                if not data:
                    state.log("MIGRATE", f"uid={uid} 拉取失败，跳过（下次续传会再试）")
                    continue
                with state.uid_lock(uid):
                    cart = state.STORE.setdefault(uid, new_cart())
                    merge_cart(cart, data.get("cnt"), data.get("vv"))
                    state.wal_append(
                        {
                            "op": "migrate",
                            "uid": uid,
                            "cnt": {k: dict(p) for k, p in cart["cnt"].items()},
                            "vv": dict(cart["vv"]),
                            "msg_id": f"migrate-{uid}-{int(time.time() * 1000)}",
                            "ts": state.now(),
                        }
                    )
                done.add(uid)
                state.log("MIGRATE", f"已迁 {uid} 第 {len(done)}/{len(keys)} 个")
            if delay > 0 and i + batch < len(remain):
                time.sleep(delay)

        # 只有全部 key 都迁成功才写 end、才把 ready 放开。
        # 修复：原先拉取失败只是 continue 跳过，循环走完仍无条件写 end，
        # 于是"有 key 没迁到"却对外宣称迁移完成——正是实验 5 要防的半截状态。
        unfinished = len(keys) - len(done)
        if unfinished > 0:
            state.MIGRATION["dirty"] = True
            state.MIGRATION["finished"] = False
            state.log("MIGRATE", f"有 {unfinished} 个 key 未迁成功，ready 保持 false，下次续传会重试")
        else:
            state.wal_append({"op": "migrate_end", "ts": state.now()})
            state.MIGRATION["dirty"] = False
            state.MIGRATION["finished"] = True
            state.log("MIGRATE", f"迁移完成，本地共 {len(state.STORE)} 个 key，ready 恢复")
    except Exception as e:  # 线程里的异常不能吞掉，要留痕
        state.log("MIGRATE", f"迁移异常中断：{type(e).__name__} {e}")
    finally:
        state.MIGRATION["active"] = False


def summary_for_log():
    """给日志用的一行摘要，避免各处重复拼字符串。"""
    m = state.MIGRATION
    if not m["total"] and not m["done"]:
        return "无迁移记录"
    total = m["total"] or "?"
    return f"迁 {len(m['done'])}/{total} 个，ready={is_ready()}"
