"""购物车的数据模型

一个购物车长这样：
  {
    "cnt": {商品: {节点: 该节点加过几次}},   # 真正的数据
    "vv":  {节点: 已处理过多少次写}          # 因果版本，用来判断新旧
  }

为什么不用简单的 {商品: 数量}：
  两个副本各自 +1。如果只存总数 3，合并时你无法区分这是
  "n1 加了 2 次 + n2 加了 1 次" 还是 "n1 加了 3 次"，
  同一个人的两次加法会被误当成重复消息丢掉。

  改成"每个副本只记自己的加法次数、总数 = 各副本相加"，
  合并就变成"每个副本取最大"——天然幂等、天然可交换、天然抗重复。
  这就是 CRDT 里计数器的思路，也是我们敢说"不丢数据"的根本原因。

  老师问"两个客户端同时加购会不会丢"，答案就在这个结构里：
  不会，因为两边加的是不同副本的计数器，合并时都保留。
"""

from vv import vv_merge


def new_cart():
    """一个空购物车。"""
    return {"cnt": {}, "vv": {}}


def total(cart):
    """把"每副本计数"折算成人能看的总数量。

    对外接口只暴露这个结果，内部结构藏起来，
    这样 PPT 上看到的是 {i001: 2}，而不是一堆嵌套字典。
    """
    return {item: sum(per.values()) for item, per in cart["cnt"].items()}


def add_local(cart, item, delta, node):
    """本节点加购：只动自己那一格计数器。"""
    per = cart["cnt"].setdefault(item, {})
    per[node] = per.get(node, 0) + delta


def merge_counters(dst, src):
    """把另一份计数器合并进来：每个 (商品, 节点) 取最大值。

    取最大而不是相加，是因为同一个节点的计数器只会单向前进。
    收到旧消息时 max 不变（幂等），收到新消息时 max 变大（前进），
    所以乱序到达、重复发送都不会把数据搞坏。
    """
    for item, per_node in src.items():
        d = dst.setdefault(item, {})
        for node, c in per_node.items():
            if c > d.get(node, 0):
                d[node] = c


def merge_cart(cart, other_cnt, other_vv):
    """把对端的 (cnt, vv) 合并进本车，返回合并后的版本向量。"""
    merge_counters(cart["cnt"], other_cnt or {})
    cart["vv"] = vv_merge(cart["vv"], other_vv or {})
    return cart["vv"]


def wire(cart):
    """打包成能通过 HTTP 发出去的形式（深拷贝一份，避免被后续修改影响）。"""
    return {
        "cnt": {item: dict(per) for item, per in cart["cnt"].items()},
        "vv": dict(cart["vv"]),
    }


def from_legacy_items(items):
    """兼容 Step 3 的旧日志格式 {商品: 数量}，把它当成"全部由 n1 加的"。

    这样升级代码后旧日志还能正常重放，不用强制清库。
    只对本地开发有意义，真实系统不会这么干（会把历史归错节点）。
    """
    return {item: {"n1": qty} for item, qty in items.items()}
