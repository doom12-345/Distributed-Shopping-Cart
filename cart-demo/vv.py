"""版本向量（Version Vector）

作用：给每次写入打一个"我经过了哪些更新"的记号，
用来回答老师必问的那个问题——两个版本谁更新？谁也没有更新？

约定：
- 版本向量是一个 dict，key 是节点名，value 是该节点已处理过的写次数
- 缺失的节点一律按 0 处理（这是老师提问的高危点，见 vv_compare 注释）
"""


def vv_compare(a, b):
    """比较两个版本向量的先后关系。

    返回四种结果之一：
      "equal"      两边完全一样
      "before"     a 是 b 的祖先，b 更新
      "after"      a 比 b 新
      "concurrent" 两者并发，谁也不包含谁（必须合并，不能直接覆盖）

    老师问"为什么不能只看时间戳"时，答案就在这个函数里：
    它只比较"谁见过谁"，完全不看墙上的钟。
    """
    # 关键：必须取并集。只遍历一边会漏掉对端独有的分量，
    # 那样 {n1:1} 和 {n1:1, n2:1} 会被误判成 equal，这是最常见的 bug。
    keys = set(a) | set(b)
    a_all_le = all(a.get(k, 0) <= b.get(k, 0) for k in keys)
    b_all_le = all(b.get(k, 0) <= a.get(k, 0) for k in keys)

    if a_all_le and b_all_le:
        return "equal"
    if a_all_le:
        return "before"
    if b_all_le:
        return "after"
    return "concurrent"


def vv_merge(a, b):
    """合并两个版本向量：逐分量取最大。

    并发冲突被合并后，新的版本号就用这个函数算出来，
    它同时"记住"了两条历史，后续比较才不会丢因果。
    """
    keys = set(a) | set(b)
    return {k: max(a.get(k, 0), b.get(k, 0)) for k in keys}


def vv_tick(vv, node_id):
    """本节点处理了一次写，把自己的计数器加一。

    返回新对象，不修改传入的 vv（避免共享引用导致"悄悄改了别人的状态"）。
    """
    new = dict(vv)
    new[node_id] = new.get(node_id, 0) + 1
    return new


def vv_le(a, b):
    """a 是否被 b 包含（a 不比 b 新）。真值表里就是 before 或 equal。"""
    return vv_compare(a, b) in ("before", "equal")


def vv_equal(a, b):
    """两个版本是否完全一致。收敛判定的依据。"""
    return vv_compare(a, b) == "equal"
