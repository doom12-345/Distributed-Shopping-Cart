"""运维接口：健康、观测、配置、清库。

这些接口不承载业务，但整个实验都靠它们取证：
  GET  /                  入口页，列出全部接口（现场演示先开这一页）
  GET  /debug/health      alive / ready —— 实验 5 靠 ready 区分"活着但没准备好"
  GET  /debug/state       三个副本各自的原始状态，所有证据图的数据来源
  GET  /debug/seen        去重表，实验 2"消息重发 3 次"的证据
  GET  /debug/peers       拓扑，说明三个进程互相认识
  POST /admin/config      运行时改 W/R/超时/故障注入，quorum 扫描和 9 个实验都靠它
  POST /admin/migrate     让本节点从别的副本搬数据，实验 5 用它制造"搬到一半"
  GET  /admin/migrate     迁移进度，演示时读这一页
  POST /admin/reset       清空数据 + 清日志 + 清去重表 + 复位注入与迁移状态
"""

import os

from flask import Blueprint, jsonify, request

import dedupe
import faults
import migrate
import replica
import state

bp = Blueprint("admin", __name__)


@bp.get("/")
def index():
    return jsonify(
        {
            "node": state.NODE_ID,
            "port": state.PORT,
            "config": state.CONFIG,
            "peers": list(replica.ALL_NODES),
            "endpoints": [
                "GET  /debug/health",
                "GET  /debug/state",
                "GET  /debug/seen",
                "GET  /debug/peers",
                "GET  /debug/faults",
                "GET  /cart/<uid>",
                "POST /cart/<uid>/add",
                "POST /cart/<uid>/cas",
                "GET  /internal/cart/<uid>",
                "GET  /internal/keys",
                "POST /internal/replicate",
                "POST /admin/config",
                "POST /admin/migrate",
                "GET  /admin/migrate",
                "POST /admin/reset",
            ],
        }
    )


@bp.get("/debug/health")
def health():
    """alive=进程活着，ready=迁移搬完没搬完（实验 5 用它区分"活着但没准备好"）。

    两个字段分开报，是因为它们回答的是两个问题：
    进程还在不在，以及它敢不敢说自己这份数据是全的。
    卡死、被杀、迁移到一半，三种情况 alive 与 ready 的组合都不一样。
    """
    return jsonify(
        {
            "alive": True,
            "ready": migrate.is_ready(),
            "node": state.NODE_ID,
            "port": state.PORT,
            "config": state.CONFIG,
            "push_timeout": replica.get_timeout(),
            "keys": len(state.STORE),
            "seen": dedupe.size(),
            "migration": migrate.progress(),
            "faults": faults.snapshot(),
        }
    )


@bp.get("/debug/faults")
def debug_faults():
    """当前注入开关的状态。录屏时先拍这一页，说明"现在是故障条件，不是系统坏了"。"""
    return jsonify(
        {
            "node": state.NODE_ID,
            "active": faults.is_active(),
            "faults": faults.snapshot(),
            "note": "全部为默认值时 active=false；改任一项都会变 true",
        }
    )


@bp.get("/debug/peers")
def debug_peers():
    """拓扑：每个副本的地址。演示时先开这一页，说明"三个进程互相认识"。"""
    return jsonify(
        {
            "self": state.NODE_ID,
            "nodes": {n: f"{h}:{p}" for n, (h, p) in replica.ALL_NODES.items()},
        }
    )


@bp.get("/debug/state")
def debug_state():
    """原始状态（含每副本计数器），不做任何折算。

    证据图 evidence.py 只读这一页，不读 /cart/<uid>。
    因为读购物车会触发读修复——拍一张"落后状态"的图，动作本身就会把它补平。
    """
    return jsonify({"node": state.NODE_ID, "keys": len(state.STORE), "store": state.STORE})


@bp.get("/debug/seen")
def debug_seen():
    """去重表：最近处理过的 msg_id。

    实验 2（消息重发 3 次）的证据就在这一页：
    同一 msg_id 只出现一次，说明第二次、第三次都被挡住了。
    """
    return jsonify({"node": state.NODE_ID, "count": dedupe.size(), "recent": dedupe.snapshot(20)})


@bp.post("/admin/config")
def admin_config():
    """运行时调 quorum 参数，不用重启三个窗口。

    quorum 扫描就靠它：W 从 1 到 3 各跑十次，看失败率怎么变。
    取值范围限制在 1..n，避免配出 ack 永远凑不齐的无效组合。

    注意：这个接口只改**收到请求的那一个节点**。
    手动 curl 时三台都要发一遍，否则三个节点的 W 不一致（quorum_scan.py 是全量发给三台的）。
    """
    body = request.get_json(force=True, silent=True) or {}
    changed = {}
    for key in ("w", "r"):
        if key in body:
            try:
                v = int(body[key])
            except (TypeError, ValueError):
                return jsonify({"ok": False, "reason": f"{key} 必须是整数"}), 400
            if not 1 <= v <= state.CONFIG["n"]:
                return jsonify(
                    {"ok": False, "reason": f"{key} 必须在 1..{state.CONFIG['n']}"}
                ), 400
            state.CONFIG[key] = v
            changed[key] = v
    if "push_timeout" in body:
        try:
            timeout_val = float(body["push_timeout"])
        except (TypeError, ValueError):
            return jsonify({"ok": False, "reason": "push_timeout 必须是数字"}), 400
        if timeout_val <= 0:
            return jsonify({"ok": False, "reason": "push_timeout 必须大于 0"}), 400
        changed["push_timeout"] = replica.set_timeout(timeout_val)
    # 故障注入参数（delay/jitter/dup/drop/pause/clock_offset）也走这里，
    # 不新增路由：现场演示时只需要记住一个地址。
    try:
        changed.update(faults.update(body))
    except ValueError as e:
        return jsonify({"ok": False, "reason": str(e)}), 400
    state.log("CONFIG", f"updated {changed} -> {state.CONFIG}  faults={faults.snapshot()}")
    return jsonify(
        {
            "ok": True,
            "changed": changed,
            "config": state.CONFIG,
            "push_timeout": replica.get_timeout(),
            "faults": faults.snapshot(),
        }
    )


@bp.post("/admin/migrate")
def admin_migrate():
    """让本节点从别的副本搬数据，用于实验 5。

    立刻返回 202，真正的搬在后台线程里跑。为什么要异步：
    同步的话这个请求会一直挂着，客户端没法在中途把进程杀掉，
    "迁移到一半宕机"这个场景就造不出来。

    batch 是每批几个 key，delay 是批间停顿。两个参数都是为了把这个
    "搬到一半"的窗口撑到肉眼可见——本地三个进程几毫秒就搬完了。
    """
    body = request.get_json(force=True, silent=True) or {}
    source = body.get("source")
    try:
        batch = max(1, int(body.get("batch", 2)))
        delay = max(0.0, float(body.get("delay", 0.0)))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "reason": "batch 与 delay 必须是数字"}), 400

    if source == state.NODE_ID:
        return jsonify({"ok": False, "reason": "不能从自己迁移"}), 400
    if source is not None and source not in replica.ALL_NODES:
        return jsonify({"ok": False, "reason": f"未知的源副本 {source}"}), 400

    ok, reason = migrate.start(source, batch, delay)
    payload = {"ok": ok, "reason": reason or None, "migration": migrate.progress()}
    return jsonify(payload), (202 if ok else 409)


@bp.get("/admin/migrate")
def admin_migrate_progress():
    """迁移进度。演示时不用看日志，读这一页就够。"""
    return jsonify(migrate.progress())


@bp.post("/admin/reset")
def reset():
    """清空数据。四样东西一起清，否则下一次实验的起点不是干净的：
    内存 STORE、去重表（不然新实验用回旧 msg_id 会被当成重复）、日志文件、
    注入开关（上一场设的 delay=10 留到下一场，会让人以为系统出问题了）。
    """
    n = len(state.STORE)
    state.STORE.clear()
    dedupe.clear()
    faults.reset()
    # 迁移状态也要复位。否则一次搬了一半的实验跑完，下一场一开始 ready 就是 false，
    # 之后所有实验的健康检查都会带着一个解释不清的异常值。
    state.MIGRATION.update(
        {"active": False, "dirty": False, "finished": False, "source": None, "total": 0}
    )
    state.MIGRATION["done"] = set()
    # 递增代号：正在跑的迁移后台线程发现代号变了会自动退出，
    # 不会把数据写回下面刚清空的 WAL，污染下一场实验的起点。
    state.MIGRATION["generation"] = state.MIGRATION.get("generation", 0) + 1
    if os.path.exists(state.WAL_PATH):
        open(state.WAL_PATH, "w", encoding="utf-8").close()
    state.log("RESET", f"cleared {n} keys，注入开关与迁移状态已复位")
    return jsonify({"ok": True, "cleared": n, "faults": faults.snapshot()})
