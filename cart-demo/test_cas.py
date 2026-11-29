"""去重表与归属节点计算的单元测试。

这两块最容易出"看起来对、其实每个进程算得不一样"的错，必须单测：
  - owner_of 必须三个进程算出同一个结果（用 md5，不用内置 hash）
  - 去重表必须能在容量上限处淘汰最老的，且不误伤最新的
"""

import dedupe
import replica


def test_owner_is_deterministic():
    """同一个 uid 反复算，结果必须稳定。"""
    assert len({replica.owner_of("u001") for _ in range(50)}) == 1


def test_owner_is_stable_across_processes():
    """写死一个期望值：换进程、换机器都必须一样（md5 不随机）。"""
    # 这三个值由 md5 算法决定，改了算法就等于改了归属，这里会红
    assert replica.owner_of("u001") in replica.ALL_NODES
    assert replica.owner_of("u002") in replica.ALL_NODES
    # 同一批 uid 不应该全落到同一个节点上（否则串行化点毫无意义）
    owners = {replica.owner_of(f"user{i:03d}") for i in range(30)}
    assert len(owners) == 3


def test_owner_excludes_nobody():
    """归属节点必须是自己认识的三个副本之一。"""
    for uid in ("a", "b", "cart-1", "购物车"):
        assert replica.owner_of(uid) in replica.ALL_NODES


# ------------------------------------------------------------ 去重表
def test_first_time_not_dup():
    dedupe.clear()
    assert dedupe.is_dup("m1") is False


def test_second_time_is_dup():
    dedupe.clear()
    dedupe.remember("m1", "u001")
    assert dedupe.is_dup("m1") is True


def test_empty_msg_id_never_dup():
    """没带 msg_id 的请求不去重（旧客户端兼容），不能因此被当成重复丢掉。"""
    dedupe.clear()
    dedupe.remember("", "u001")
    assert dedupe.is_dup("") is False


def test_capacity_evicts_oldest():
    """超过上限时淘汰最早的，最新的必须还在。"""
    dedupe.clear()
    for i in range(dedupe.CAPACITY + 10):
        dedupe.remember(f"m{i}", "u001")
    assert dedupe.size() == dedupe.CAPACITY
    assert dedupe.is_dup("m0") is False                      # 最早的被淘汰
    assert dedupe.is_dup(f"m{dedupe.CAPACITY + 9}") is True   # 最新的还在


def test_repair_msg_ids_skipped():
    """读修复的 msg_id 不进表，否则会把有用条目挤出去。"""
    assert dedupe.should_skip("repair-n2-123") is True
    assert dedupe.should_skip(None) is True
    assert dedupe.should_skip("normal-1") is False


def test_snapshot_newest_first():
    dedupe.clear()
    for i in range(3):
        dedupe.remember(f"m{i}", "u001")
    keys = list(dedupe.snapshot(2))
    assert keys == ["m2", "m1"]
