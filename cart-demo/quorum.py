"""quorum 读写：W 个确认才算写成功，R 份读里取最新并顺手修好落后的副本。

这两个函数是本项目的核心判定，也是老师提问最集中的地方：
  - "写入成功表示几个节点有数据？"        → write_quorum 的 ok 判定
  - "W 从 2 改成 1 会失去什么？"         → ack 与 w 的比较，改一下 config 就能跑出数
  - "为什么客户端会读到旧值？"            → read_quorum 的 R
  - "重启的节点怎么追平？"                → gather 返回的 lagging + self_lagging

故意不合并成一个函数：
  写和读的失败处理完全不同。写不到 W 就明确报失败；
  读不到 R 只降级标记，仍然把能读到的数据返回——可用性优先。
"""

import replica
from model import merge_cart
from vv import vv_compare


def write_quorum(uid, cnt, vv, msg_id, w, timeout=None):
    """写入并统计真实确认数。

    三个类别的区别（这是答辩最容易被追问的一点）：
      applied  对方真的把这次写合并进了自己的数据
      synced   对方回了一个"我比你还新/一样"，没写入但数据不旧于本次
               ——它已经持有这份数据，算进 quorum 是合理的
      failed   完全没回应（超时 / 连接被拒 / HTTP 错误），不能算

    ack = 1（自己）+ applied + synced。ack >= w 才返回成功。
    """
    acked, failed = replica.push_write(uid, cnt, vv, msg_id, timeout)
    applied = [a["node"] for a in acked if a.get("applied")]
    synced = [a["node"] for a in acked if not a.get("applied")]
    ack = 1 + len(applied) + len(synced)
    return {
        "ack": ack,
        "w": w,
        "ok": ack >= w,
        "applied": applied,
        "synced": synced,
        "failed": failed,
    }


def gather(uid, local, r, timeout=None):
    """读：本地 + 其他副本，合并成一个"最新视图"，并标出谁落后了。

    参数 local 是本地的原始结构 {cnt, vv}（深拷贝过，改它不影响 STORE）。

    返回 dict：
      merged       合并后的 {cnt, vv}，这才是对外展示的内容
      sources      这次真正读到的节点（含自己）
      failed       没读到的节点
      lagging      版本比自己旧的副本 —— 需要读修复推送
      self_lagging True 表示本地才是落后的那个 —— 需要写回本地
      ok           len(sources) >= r，即 R 份读凑齐了
    """
    merged = {
        "cnt": {item: dict(per) for item, per in local["cnt"].items()},
        "vv": dict(local["vv"]),
    }
    sources, failed, peer_vv = [replica.NODE_ID], [], {}

    for name in replica.others():
        got = replica.fetch_from(name, uid, timeout)
        if got is None:
            failed.append(name)
            continue
        sources.append(name)
        peer_vv[name] = got.get("vv") or {}
        # 合并时不看新旧，直接每个 (商品, 节点) 取最大 —— 天然幂等
        merge_cart(merged, got.get("cnt") or {}, got.get("vv") or {})

    # 谁落后：它的版本被 merged 包含，说明 merged 里有它没有的东西
    lagging = [n for n, v in peer_vv.items() if vv_compare(v, merged["vv"]) == "before"]

    return {
        "merged": merged,
        "sources": sources,
        "failed": failed,
        "lagging": lagging,
        "self_lagging": vv_compare(local["vv"], merged["vv"]) == "before",
        "ok": len(sources) >= r,
    }
