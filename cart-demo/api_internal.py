"""副本之间的接口：收推送、供拉取。

这两个接口不对外，只给另外两个副本用：
  POST /internal/replicate     收别人推过来的写
  GET  /internal/cart/<uid>    让别人来拉我的原始状态
  GET  /internal/keys          让别人来拉我的 key 名单（迁移用）

为什么单独一个文件：
  这是"分布式"真正发生的地方。老师问"两个副本数据不一样时听谁的"，
  答案就在 replicate 那三段判定里，一屏能看完。
"""

import time

from flask import Blueprint, jsonify, request

import dedupe
import faults
import state
from model import merge_cart, new_cart, total, wire
from vv import vv_compare

bp = Blueprint("internal", __name__)


def _inbound_delay():
    """内部请求到达后先挂住一会儿，模拟网络延迟（delay/jitter）和进程卡死（pause）。

    为什么做在接收侧：发送侧 sleep 再发请求，客户端的 timeout 不计那段 sleep，
    延迟 60 秒也永远不会超时，演示就假了。做在接收侧才是"发出去了没回"，
    timeout 才会真的触发。

    为什么两个参数不合并：
      delay 是"网络慢"——每次随机、有抖动，会造成乱序；
      pause 是"进程不动了"——每次固定、无抖动，只影响吞吐。
      报告里要当成两类故障写，混成一句"我们注入了延迟"会被追问。

    为什么健康检查不受影响：
      注入只挂在内部接口上。/debug/health 立刻返回 true，
      而内部请求一直挂着 —— 这就是"它还活着，但它答不上话"，
      和"进程被杀掉"（连接直接被拒）是两种完全不同的现象。
    """
    d = faults.delay_seconds()
    if d > 0:
        state.log("DELAY", f"注入延迟 {d:.1f}s，本条内部请求晚到")
        time.sleep(d)
    s = faults.pause_seconds()
    if s > 0:
        state.log("PAUSE", f"注入卡死 {s}s，内部请求挂起（健康检查照常立刻返回）")
        time.sleep(s)


@bp.post("/internal/replicate")
def replicate():
    """接收别的副本推过来的写（也接收读修复推过来的补齐数据）。

    判定逻辑（答辩重点）：
      1. 对方的版本比自己旧或一样 → 这条消息没带来新信息，直接丢（stale）
      2. 对方的版本比自己新       → 覆盖合并
      3. 两边互不包含（并发）     → 合并，两个副本的计数器都保留
    第 3 种就是实验 2（网络分区）里会发生的情况：
    我们不会让任何一边的数据消失，而是两边都留着。
    """
    body = request.get_json(force=True, silent=True) or {}
    uid = body.get("uid")
    cnt = body.get("cnt") or {}
    vv_in = body.get("vv") or {}
    msg_id = body.get("msg_id")

    if not uid:
        return jsonify({"applied": False, "reason": "no uid"}), 400

    _inbound_delay()

    with state.uid_lock(uid):
        cart = state.STORE.setdefault(uid, new_cart())

        # 重复消息：第一次已经合并过了，这里什么都不做，但仍然回 applied=True，
        # 因为"这份数据我已经有了"对发送方来说就是确认成功。
        if not dedupe.should_skip(msg_id) and dedupe.is_dup(msg_id):
            state.log("DEDUP", f"uid={uid} 收到重复消息 {msg_id}，不重复合并")
            return jsonify(
                {
                    "applied": True,
                    "dedup": True,
                    "cmp": "dup",
                    "items": total(cart),
                    "vv": cart["vv"],
                }
            )

        cmp = vv_compare(vv_in, cart["vv"])
        if cmp in ("before", "equal"):
            state.log("STALE", f"uid={uid} 收到旧版本 {vv_in} <= {cart['vv']}，丢弃")
            return jsonify({"applied": False, "reason": "stale", "cmp": cmp, "vv": cart["vv"]})

        merge_cart(cart, cnt, vv_in)
        state.wal_append(
            {
                "op": "replicate",
                "uid": uid,
                "cnt": {i: dict(p) for i, p in cart["cnt"].items()},
                "vv": dict(cart["vv"]),
                "msg_id": msg_id,
                "ts": state.now(),
            }
        )
        if not dedupe.should_skip(msg_id):
            dedupe.remember(msg_id, uid)
        snap = wire(cart)

    state.log("REPL", f"uid={uid} 来自 {msg_id} cmp={cmp} items={total(snap)} vv={snap['vv']}")
    return jsonify({"applied": True, "cmp": cmp, "items": total(snap), "vv": snap["vv"]})


@bp.get("/internal/keys")
def internal_keys():
    """列出本节点手里的全部 uid。新副本迁移时靠它知道要搬哪些 key。

    只给名字不给数据。迁移方拿到名单后按批拉 /internal/cart/<uid>，
    这样才能做到"搬一半死了，重启接着搬"——一次性返回全部数据的话，
    中途失败就等于全白干。
    """
    _inbound_delay()
    uids = sorted(state.STORE)
    return jsonify({"node": state.NODE_ID, "count": len(uids), "uids": uids})


@bp.get("/internal/cart/<uid>")
def internal_cart(uid):
    """给其他副本拉数据用。返回原始结构，不折算。

    为什么不能返回折算后的总数量：
      修复需要每个副本的计数器（谁加了几次），只有总数没法安全合并——
      把 n1 的 2 件当成 n2 的 2 件写回去，会直接造出重复数据。
    """
    _inbound_delay()
    with state.uid_lock(uid):
        cart = wire(state.STORE.get(uid, new_cart()))
    return jsonify({"uid": uid, "cnt": cart["cnt"], "vv": cart["vv"], "node": state.NODE_ID})
