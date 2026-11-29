"""版本向量的单元测试。

这 9 条用例就是你的"护身符"：老师问"这行删掉会怎样"，
你改坏哪一条，对应的用例就会红。
运行：在 cart-demo 目录下执行  python -m pytest test_vv.py -v
"""

from vv import vv_compare, vv_merge, vv_tick, vv_le


def test_01_两个空版本相等():
    assert vv_compare({}, {}) == "equal"


def test_02_同节点递增_前者更旧():
    assert vv_compare({"n1": 1}, {"n1": 2}) == "before"
    assert vv_compare({"n1": 2}, {"n1": 1}) == "after"


def test_03_一方包含另一方_前者更新():
    assert vv_compare({"n1": 1, "n2": 1}, {"n1": 1}) == "after"
    assert vv_le({"n1": 1}, {"n1": 1, "n2": 1}) is True


def test_04_两人各改各的_判定为并发():
    a = {"n1": 2, "n2": 1}
    b = {"n1": 1, "n2": 2}
    assert vv_compare(a, b) == "concurrent"
    # 并发必须是对称的，否则合并逻辑会偏向某一方
    assert vv_compare(b, a) == "concurrent"


def test_05_缺失的分量必须当作0():
    # 这是最容易写错、也是老师最可能追问的一条：
    # {n1:1} 看起来"比 {n1:1,n2:1} 少一个 key"，
    # 如果实现里只遍历 a 的 key，就会误判成 equal。
    assert vv_compare({"n1": 1}, {"n1": 1, "n2": 1}) == "before"
    assert vv_compare({"n1": 1, "n2": 1}, {"n1": 1}) == "after"


def test_06_合并取逐分量最大值():
    assert vv_merge({"n1": 2, "n2": 1}, {"n1": 1, "n2": 2}) == {"n1": 2, "n2": 2}


def test_07_合并必须可交换且幂等():
    a = {"n1": 2, "n2": 1}
    b = {"n1": 1, "n2": 2}
    assert vv_merge(a, b) == vv_merge(b, a)      # 可交换：谁先合并结果一样
    assert vv_merge(a, a) == a                   # 幂等：合并自己不变


def test_08_自增只动自己的分量且不改原对象():
    original = {"n1": 1}
    new = vv_tick(original, "n2")
    assert new == {"n1": 1, "n2": 1}
    assert original == {"n1": 1}                 # 原对象不能被改
    assert vv_tick({"n1": 1}, "n1") == {"n1": 2}


def test_09_分区两侧产生的版本会被判为并发():
    # 模拟实验 2：n1 与 n2 分区后各自加购一次
    branch_a = vv_tick({"n1": 0, "n2": 0}, "n1")   # {"n1":1,"n2":0}
    branch_b = vv_tick({"n1": 0, "n2": 0}, "n2")   # {"n1":0,"n2":1}
    assert vv_compare(branch_a, branch_b) == "concurrent"
    merged = vv_merge(branch_a, branch_b)
    assert merged == {"n1": 1, "n2": 1}
    # 合并后的版本必须比两个分支都新，否则后续比较会错乱
    assert vv_compare(merged, branch_a) == "after"
    assert vv_compare(merged, branch_b) == "after"
