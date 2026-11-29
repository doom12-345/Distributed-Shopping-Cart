"""用户接口：加购、CAS、读购物车。

这三个接口是整个项目的业务面，也是答辩要讲的全部动作：
  POST /cart/<uid>/add   加购（要求 W 个副本确认才算成功）
  POST /cart/<uid>/cas   带条件的改数量（冲突返回 409，不互相覆盖）
  GET  /cart/<uid>       读（凑 R 份取最新，顺手把落后的副本补上）

两个最容易被追问的点，分别写在对应函数的 docstring 里：
  - 加购为什么"先落盘再返回、推送放锁外"
  - CAS 为什么必须转给归属副本裁决
"""

import time

from flask import Blueprint, jsonify, request

import dedupe
import quorum
import replica
import state
from model import add_local, merge_cart, new_cart, total, wire
from vv import vv_tick

bp = Blueprint("cart", __name__)


@bp.post("/cart/<uid>/add")
def add_item(uid):
    """加购 → 本地落盘 → 推给其他副本 → 凑够 W 个确认才算成功。

    两个关键顺序：
      1. 先落盘再返回。顺序反了，"写入成功"就不代表数据在盘上。
      2. 推送放在锁外面。如果一边拿锁一边等对方回包，两个节点同时写
         就会互相等对方的锁直到超时——分布式里最经典的死锁。

    注意 W 不达标时的语义：本地其实已经写了，但我们对客户端说失败。
    这就是真实系统里"失败但可能已生效"的窗口，也正是 msg_id 去重的原因
    ——客户端重试时不能把同一件商品加两次。
    """
    body = request.get_json(force=True, silent=True) or {}
    item = body.get("item", "i001")
    try:
        delta = int(body.get("delta", 1))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "reason": "bad_delta"}), 400
    # G-Counter 用 max 合并，默认基线 0，负数会被对端忽略导致 vv 前进但数据没到。
    # 与 CAS 保持一致：只支持增加，减少需要 PN-counter（见报告局限）。
    if delta <= 0:
        return jsonify(
            {"ok": False, "reason": "add_only_increase",
             "note": "G-Counter 只支持增加；减少需要 PN-counter 双计数器"}
        ), 400
    msg_id = body.get("msg_id")

    with state.uid_lock(uid):
        if dedupe.is_dup(msg_id):
            cart = wire(state.STORE.get(uid, new_cart()))
            duplicated = True
        else:
            duplicated = False
            cart = state.STORE.setdefault(uid, new_cart())
            add_local(cart, item, delta, state.NODE_ID)
            cart["vv"] = vv_tick(cart["vv"], state.NODE_ID)
            state.wal_append(
                {
                    "op": "add",
                    "uid": uid,
                    "item": item,
                    "delta": delta,
                    "cnt": {i: dict(p) for i, p in cart["cnt"].items()},
                    "vv": dict(cart["vv"]),
                    "msg_id": msg_id,
                    "ts": state.now(),
                }
            )
            dedupe.remember(msg_id, uid)
            snap = wire(cart)

    if duplicated:
        # 重复请求：数据不再改，但仍然重新推一次并核对 quorum。
        # 为什么不能直接返回 200——上一次可能 W 不达标（503），
        # 如果这次不重新推，"返回成功"就变成了一句空话。
        # 顺带的好处：原来没收到的那几个副本，这次会补上（类似 hinted handoff）。
        snap = cart
        res = quorum.write_quorum(uid, snap["cnt"], snap["vv"], msg_id, state.CONFIG["w"])
        state.log(
            "DEDUP",
            f"uid={uid} msg_id={msg_id} 重复请求，不重复生效；重新推一次 ack={res['ack']}",
        )
        out = {
            "ok": res["ok"],
            "dedup": True,
            "uid": uid,
            "node": state.NODE_ID,
            "ack": res["ack"],
            "w": res["w"],
            "applied": res["applied"],
            "synced": res["synced"],
            "failed": res["failed"],
            "items": total(snap),
            "vv": snap["vv"],
            "note": "同一 msg_id 已处理过，本次未重复生效",
        }
        if not res["ok"]:
            out["reason"] = "quorum_not_reached"
            return jsonify(out), 503
        return jsonify(out)

    res = quorum.write_quorum(uid, snap["cnt"], snap["vv"], msg_id, state.CONFIG["w"])
    body_out = {
        "ok": res["ok"],
        "uid": uid,
        "ack": res["ack"],
        "w": res["w"],
        "applied": res["applied"],
        "synced": res["synced"],
        "failed": res["failed"],
        "node": state.NODE_ID,
        "items": total(snap),
        "vv": snap["vv"],
    }

    if not res["ok"]:
        state.log(
            "W-FAIL",
            f"uid={uid} {item}{delta:+d} ack={res['ack']}<W={res['w']} 本地已写但未达 quorum",
        )
        body_out["reason"] = "quorum_not_reached"
        return jsonify(body_out), 503

    state.log(
        "ADD",
        f"uid={uid} {item}{delta:+d} ack={res['ack']} items={total(snap)} vv={snap['vv']}"
        + (f" failed={[f['node'] for f in res['failed']]}" if res["failed"] else ""),
    )
    return jsonify(body_out)


@bp.post("/cart/<uid>/cas")
def cas_update(uid):
    """CAS：仅当"这件商品当前数量仍等于 expect"时才 +delta，否则返回 409。

    为什么必须转给归属副本（replica.owner_of）：
      如果两个客户端各自在自己节点上"读一下、比一下、写进去"，
      两边都会看到当前是 2，都写成功，最后变成 4（合并会保留两边）。
      想让一个 200、一个 409，就必须有唯一的裁决点。我们选 uid 的归属副本做裁决，
      所以非归属节点收到 CAS 会转过去。

    为什么这里敢在锁里发网络请求（和加购相反）：
      /internal/cart 只读本地快照，不会再回调任何节点，构不成环路。
      加购那边必须放锁外，是因为两个节点会互相推送、互相等锁（经典死锁）。

    代价（报告里要写）：
      这个 uid 的 CAS 全部串行在一个节点上，吞吐受它限制。
      这就是"单 key 热点"的真实来源，比"网络慢"更准确。
    """
    body = request.get_json(force=True, silent=True) or {}
    item = body.get("item")
    delta = int(body.get("delta", 1))
    msg_id = body.get("msg_id")
    expect = body.get("expect")
    expect_vv = body.get("expect_vv")

    if not item:
        return jsonify({"ok": False, "reason": "missing item"}), 400
    if delta <= 0:
        return jsonify(
            {
                "ok": False,
                "reason": "cas_only_increase",
                "note": "本实现只支持增加；减少需要 PN-counter 双计数器，见报告局限一节",
            }
        ), 400
    if expect is None and expect_vv is None:
        return jsonify({"ok": False, "reason": "missing_expect"}), 400

    # 非归属节点：整包转给裁决者，自己不判断
    owner = replica.owner_of(uid)
    if owner != state.NODE_ID:
        code, out = replica.forward_cas(uid, body)
        out["forwarded_by"] = state.NODE_ID
        out["owner"] = owner
        state.log("CAS-FWD", f"uid={uid} 非归属节点，转给 {owner}")
        return jsonify(out), code

    with state.uid_lock(uid):
        if not dedupe.should_skip(msg_id) and dedupe.is_dup(msg_id):
            cart = wire(state.STORE.get(uid, new_cart()))
            state.log("DEDUP", f"uid={uid} msg_id={msg_id} 重复 CAS，未重复生效")
            return jsonify(
                {
                    "ok": True,
                    "dedup": True,
                    "cas": True,
                    "uid": uid,
                    "node": state.NODE_ID,
                    "items": total(cart),
                    "vv": cart["vv"],
                }
            )

        # 先把别的副本的最新状态合并进来，保证"比较"是基于全量事实。
        # 修复：在临时副本上比较，不直接改 STORE 真实对象。
        # 原先 409 分支会在 merge 之后直接 return，内存变了却没写 WAL，
        # 进程一重启就回退到合并前的旧值（vv 也回退），读修复依据失真。
        local = wire(state.STORE.get(uid, new_cart()))
        g = quorum.gather(uid, local, state.CONFIG["r"])
        candidate = wire(local)
        merge_cart(candidate, g["merged"]["cnt"], g["merged"]["vv"])

        cur = total(candidate).get(item, 0)

        if expect is not None and cur != int(expect):
            state.log("CAS-409", f"uid={uid} {item} 期望 {expect} 实际 {cur}，冲突")
            return jsonify(
                {
                    "ok": False,
                    "reason": "conflict",
                    "cas": True,
                    "uid": uid,
                    "node": state.NODE_ID,
                    "item": item,
                    "expect": int(expect),
                    "actual": cur,
                    "items": total(candidate),
                    "vv": candidate["vv"],
                }
            ), 409

        if expect_vv is not None and candidate["vv"] != expect_vv:
            state.log("CAS-409", f"uid={uid} 版本向量已变 {expect_vv} -> {candidate['vv']}")
            return jsonify(
                {
                    "ok": False,
                    "reason": "conflict_vv",
                    "cas": True,
                    "uid": uid,
                    "node": state.NODE_ID,
                    "expect_vv": expect_vv,
                    "actual_vv": candidate["vv"],
                }
            ), 409

        # 比较通过才把合并结果写回真实 STORE——此时马上写 WAL，内存与磁盘一致
        cart = state.STORE.setdefault(uid, new_cart())
        merge_cart(cart, candidate["cnt"], candidate["vv"])
        add_local(cart, item, delta, state.NODE_ID)
        cart["vv"] = vv_tick(cart["vv"], state.NODE_ID)
        state.wal_append(
            {
                "op": "cas",
                "uid": uid,
                "item": item,
                "delta": delta,
                "cnt": {i: dict(p) for i, p in cart["cnt"].items()},
                "vv": dict(cart["vv"]),
                "msg_id": msg_id,
                "ts": state.now(),
            }
        )
        if not dedupe.should_skip(msg_id):
            dedupe.remember(msg_id, uid)
        snap = wire(cart)

    res = quorum.write_quorum(uid, snap["cnt"], snap["vv"], msg_id, state.CONFIG["w"])
    out = {
        "ok": res["ok"],
        "cas": True,
        "uid": uid,
        "node": state.NODE_ID,
        "item": item,
        "from": cur,
        "to": cur + delta,
        "ack": res["ack"],
        "w": res["w"],
        "applied": res["applied"],
        "synced": res["synced"],
        "failed": res["failed"],
        "items": total(snap),
        "vv": snap["vv"],
    }

    if not res["ok"]:
        state.log(
            "W-FAIL", f"uid={uid} CAS {item} ack={res['ack']}<W={res['w']} 本地已写但未达 quorum"
        )
        out["reason"] = "quorum_not_reached"
        return jsonify(out), 503

    state.log(
        "CAS-OK", f"uid={uid} {item} {cur}->{cur + delta} ack={res['ack']} vv={snap['vv']}"
    )
    return jsonify(out)


@bp.get("/cart/<uid>")
def read_cart(uid):
    """读购物车：凑 R 份 → 合并取最新 → 修复落后的那个。

    读修复是这里最有价值的一段，也是"重启后追不平"的正面答案。
    它把"最终一致"从口号变成了 5 秒内能看见的动作。

    注意顺序：先判自己落后（写回本地），再处理别人落后（推给别人）。
    两段分开写，是因为它们的失败后果不一样：
    自己写回失败只是这次没修上；推别人失败说明对方不可达，可能已经宕机。
    """
    with state.uid_lock(uid):
        local = wire(state.STORE.get(uid, new_cart()))

    g = quorum.gather(uid, local, state.CONFIG["r"])
    merged = g["merged"]
    repaired = []

    # 1) 本地落后 → 先把最新的写回本地
    if g["self_lagging"]:
        with state.uid_lock(uid):
            cart = state.STORE.setdefault(uid, new_cart())
            merge_cart(cart, merged["cnt"], merged["vv"])
            state.wal_append(
                {
                    "op": "repair",
                    "uid": uid,
                    "cnt": {i: dict(p) for i, p in cart["cnt"].items()},
                    "vv": dict(cart["vv"]),
                    "msg_id": f"repair-self-{int(time.time() * 1000)}",
                    "ts": state.now(),
                }
            )
        repaired.append(state.NODE_ID)
        state.log("REPAIR", f"uid={uid} 本地落后，已按 {merged['vv']} 补齐")

    # 2) 别的副本落后 → 把最新的推给它
    for name in g["lagging"]:
        ok = replica.push_to(
            name, uid, merged["cnt"], merged["vv"], f"repair-{name}-{int(time.time() * 1000)}"
        )
        if ok:
            repaired.append(name)
            state.log("REPAIR", f"uid={uid} {name} 落后，已推 {merged['vv']} 过去")

    state.log(
        "READ",
        f"uid={uid} items={total(merged)} vv={merged['vv']} sources={g['sources']}"
        + (f" repaired={repaired}" if repaired else "")
        + ("" if g["ok"] else f" 降级：只凑到 {len(g['sources'])}<R={state.CONFIG['r']}"),
    )
    return jsonify(
        {
            "uid": uid,
            "items": total(merged),
            "vv": merged["vv"],
            "sources": g["sources"],
            "failed": g["failed"],
            "repaired": repaired,
            "quorum_ok": g["ok"],
            "degraded": not g["ok"],
            "node": state.NODE_ID,
        }
    )
