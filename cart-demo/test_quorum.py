"""quorum 判定逻辑的单元测试（不需要真的起三个节点）。

用 monkeypatch 把网络调用换成假函数，只测"算得对不对"：
  ack 怎么数、W 怎么判、合并后谁落后。
网络本身通不通，靠三个窗口的实测，不靠单测。
"""

import quorum
import replica

LOCAL = {"cnt": {"i001": {"n1": 1}}, "vv": {"n1": 1}}


def fake_peers(monkeypatch, data=None, down=()):
    """假装有三个副本：data 是能读到的，down 里的拉不到。"""
    data = data or {}
    monkeypatch.setattr(replica, "others", lambda: {"n2": ("h", 1), "n3": ("h", 2)})
    monkeypatch.setattr(
        replica, "fetch_from", lambda name, uid, timeout=None: None if name in down else data.get(name)
    )


def fake_push(monkeypatch, applied=(), stale=(), down=()):
    """假装推写：applied 会写入，stale 会回 applied=False，down 会超时。"""

    def _push(uid, cnt, vv, msg_id, timeout=None):
        acked = [{"node": n, "applied": True} for n in applied]
        acked += [{"node": n, "applied": False} for n in stale]
        failed = [{"node": n, "error": "timeout"} for n in down]
        return acked, failed

    monkeypatch.setattr(replica, "push_write", _push)


# ------------------------------------------------------------ 写：ack 怎么算
def test_write_all_alive(monkeypatch):
    """三个都活着，W=2：ack=3，成功。"""
    fake_push(monkeypatch, applied=["n2", "n3"])
    r = quorum.write_quorum("u1", {}, {}, "m1", w=2)
    assert (r["ack"], r["ok"]) == (3, True)
    assert r["applied"] == ["n2", "n3"]


def test_write_one_dead(monkeypatch):
    """死一个，W=2：ack=2，仍然成功。这是实验 1 的预期结果。"""
    fake_push(monkeypatch, applied=["n2"], down=["n3"])
    r = quorum.write_quorum("u1", {}, {}, "m1", w=2)
    assert (r["ack"], r["ok"]) == (2, True)
    assert r["failed"][0]["node"] == "n3"


def test_write_two_dead_fails(monkeypatch):
    """死两个，W=2：ack=1 < 2，必须判失败。"""
    fake_push(monkeypatch, down=["n2", "n3"])
    r = quorum.write_quorum("u1", {}, {}, "m1", w=2)
    assert (r["ack"], r["ok"]) == (1, False)


def test_write_stale_counts_as_synced(monkeypatch):
    """对方回"我比你还新"，没写入但数据不旧于本次，算进 quorum。"""
    fake_push(monkeypatch, applied=["n2"], stale=["n3"])
    r = quorum.write_quorum("u1", {}, {}, "m1", w=2)
    assert r["ack"] == 3
    assert r["synced"] == ["n3"] and r["applied"] == ["n2"]


def test_write_w3_needs_all(monkeypatch):
    """W=3 时死一个就不算成功 —— 这就是"W 调高换一致性，牺牲可用性"。"""
    fake_push(monkeypatch, applied=["n2"], down=["n3"])
    r = quorum.write_quorum("u1", {}, {}, "m1", w=3)
    assert (r["ack"], r["ok"]) == (2, False)


# ------------------------------------------------------------ 读：合并与落后判定
def test_gather_self_lagging(monkeypatch):
    """本地落后：n2 已经到 vv={n1:2}，本地还是 {n1:1}，合并后本地要补。"""
    fake_peers(monkeypatch, data={"n2": {"cnt": {"i001": {"n1": 2}}, "vv": {"n1": 2}}})
    g = quorum.gather("u1", LOCAL, r=2)
    assert g["merged"]["vv"] == {"n1": 2}
    assert g["self_lagging"] is True
    assert g["lagging"] == []


def test_gather_peer_lagging(monkeypatch):
    """本地是最新的：n2 落后，要推给它；本地不需要补。"""
    fake_peers(
        monkeypatch,
        data={"n2": {"cnt": {"i001": {"n1": 1}}, "vv": {"n1": 1}}},
    )
    g = quorum.gather("u1", {"cnt": {"i001": {"n1": 3}}, "vv": {"n1": 3}}, r=2)
    assert g["self_lagging"] is False
    assert g["lagging"] == ["n2"]


def test_gather_merges_concurrent(monkeypatch):
    """并发写：n1 加了 i001，n2 加了 i002，两边互不包含，合并后两件都在。"""
    fake_peers(
        monkeypatch,
        data={"n2": {"cnt": {"i002": {"n2": 1}}, "vv": {"n2": 1}}},
    )
    g = quorum.gather("u1", LOCAL, r=2)
    assert g["merged"]["cnt"] == {"i001": {"n1": 1}, "i002": {"n2": 1}}
    assert g["merged"]["vv"] == {"n1": 1, "n2": 1}
    assert g["lagging"] == ["n2"]          # 两个都只看到一半，互相都得补
    assert g["self_lagging"] is True


def test_gather_degrades_when_r_not_met(monkeypatch):
    """R=3 但只凑到 2 份：标记降级，但数据照返回（可用性优先）。"""
    fake_peers(monkeypatch, data={"n2": {"cnt": {}, "vv": {}}}, down=["n3"])
    g = quorum.gather("u1", LOCAL, r=3)
    assert g["ok"] is False
    assert g["sources"] == [replica.NODE_ID, "n2"]
    assert g["failed"] == ["n3"]


def test_gather_missing_peer_no_crash(monkeypatch):
    """所有副本都拉不到：不能崩，返回本地数据 + 降级标记。"""
    fake_peers(monkeypatch, down=["n2", "n3"])
    g = quorum.gather("u1", LOCAL, r=2)
    assert g["merged"]["vv"] == {"n1": 1}
    assert g["ok"] is False
    assert g["sources"] == ["n1"]
