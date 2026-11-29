"""物理时钟（LWW）与版本向量（VV）的对比：把"为什么不能用物理时钟"算给你看。

这个脚本不连服务，纯本地计算。因为它要证明的是一件"如果当初选错方案会怎样"的事，
线上跑不出来（线上本来就是对的，错的在别处）。

两个失败模式，分开看更清楚：

  失败模式 1：并发写本来就没有先后，LWW 却硬要排一个
    A 在 n1 加 1 件、B 在 n2 加 1 件，两人互相没看见（这就是并发）。
    正确答案是 2 件。LWW 会说"B 的时间戳更大，听 B 的"，于是 A 加的那件消失。
    —— 注意这时时钟一点问题都没有。LWW 的病根是"拿时间先后当因果先后"。

  失败模式 2：时钟一歪，连"谁后写"都能判反
    A 先写、B 后写，但 B 的机器时钟慢了 200 秒。
    LWW 会认为 A 更新，用旧值覆盖新值。这不是丢一件，是把已经确认的数据改回去。

版本向量的做法：先问"这两个版本谁包含谁"。
  互不包含 → 并发 → 两边都留着（每个副本的计数器取最大），数量 = 相加。

用法：
  python lww_vs_vv.py
输出：
  控制台表格 + evidence/lww_vs_vv_<时间>.txt
"""

import datetime
import os

from model import merge_cart, new_cart, total
from vv import vv_compare, vv_merge

BASE = os.path.dirname(os.path.abspath(__file__))
ITEM = "i001"


def lww_pick(a, b):
    """Last Write Wins：谁的时间戳大就整份覆盖谁。

    这就是"只用物理时钟"的方案。它简单、常见、出事时最难解释。
    注意它比较的是"整份状态"，所以输的那一边的东西会整体消失。
    """
    return a if a["ts"] >= b["ts"] else b


def vv_merge_carts(a, b):
    """版本向量的做法：不排序，直接合并。"""
    cart = new_cart()
    merge_cart(cart, a["cnt"], a["vv"])
    merge_cart(cart, b["cnt"], b["vv"])
    return cart


def run_case(title, a, b, expect_total, expect_note):
    lines = []
    lines.append(f"【{title}】")
    lines.append(f"  A(n1)  真实时刻 {a['real']}  记录时间戳 {a['ts']}  每副本计数 {a['cnt'][ITEM]}")
    lines.append(f"  B(n2)  真实时刻 {b['real']}  记录时间戳 {b['ts']}  每副本计数 {b['cnt'][ITEM]}")
    lines.append(f"  版本向量判定 A vs B：{vv_compare(a['vv'], b['vv'])}")

    vv_cart = vv_merge_carts(a, b)
    vv_total = total(vv_cart).get(ITEM, 0)
    lww_win = lww_pick(a, b)
    lww_total = sum(lww_win["cnt"].get(ITEM, {}).values())
    lww_who = "A" if lww_win is a else "B"

    lines.append(f"  版本向量合并 -> {vv_cart['cnt'][ITEM]}  总数 {vv_total} 件")
    lines.append(f"  LWW 选 {lww_who}（ts 最大）  -> 总数 {lww_total} 件")
    lines.append(f"  正确结果：{expect_total} 件 —— {expect_note}")
    good = vv_total == expect_total and lww_total != expect_total
    lines.append(f"  结论：{'版本向量正确，LWW 出错（丢数据）' if good else '需要人工复核'}")
    return lines, good


def main():
    out = []
    out.append(f"LWW vs Version Vector   {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    out.append("场景：购物车，两个人各加 1 件（并发）。正确答案恒为 2 件。")
    out.append("")

    # 场景 1：时钟完全正常，只是两个人同时写
    a1 = {"real": 1000, "ts": 1000, "cnt": {ITEM: {"n1": 1}}, "vv": {"n1": 1}}
    b1 = {"real": 1005, "ts": 1005, "cnt": {ITEM: {"n2": 1}}, "vv": {"n2": 1}}
    l1, ok1 = run_case(
        "场景 1：并发写，时钟正常", a1, b1, 2, "两人各加一件，谁也没覆盖谁"
    )
    out += l1
    out.append("")

    # 场景 2：B 的机器时钟慢了 200 秒
    a2 = {"real": 1000, "ts": 1000, "cnt": {ITEM: {"n1": 1}}, "vv": {"n1": 1}}
    b2 = {"real": 1010, "ts": 810, "cnt": {ITEM: {"n2": 1}}, "vv": {"n2": 1}}
    l2, ok2 = run_case(
        "场景 2：B 的时钟慢了 200 秒", a2, b2, 2, "B 后写，不能因为它时钟慢就丢掉"
    )
    out += l2
    out.append("")

    # 场景 3：把 n2 的时钟拨快 60 秒，看 VV 是否被影响。
    # 实验 8 注入的是回拨，方向相反但结论一样：判定不读时钟。
    a3 = {"real": 1000, "ts": 1000, "cnt": {ITEM: {"n1": 3}}, "vv": {"n1": 3}}
    b3 = {"real": 1005, "ts": 1065, "cnt": {ITEM: {"n2": 1}}, "vv": {"n2": 1}}
    l3, ok3 = run_case(
        "场景 3：n2 时钟拨快 60 秒", a3, b3, 4, "n1 的 3 件 + n2 的 1 件"
    )
    out += l3
    out.append("")

    out.append("一句话总结：")
    out.append("  版本向量比较的是\"谁见过谁\"，不是\"谁的表走得快\"。")
    out.append("  所以把任何一个节点的时钟拨快一分钟，vv_compare 的输出一个字都不会变；")
    out.append("  而 LWW 在场景 1 就已经错了 —— 它在故障发生之前就是错的。")
    out.append("")
    merged_vv = vv_merge(a1["vv"], b1["vv"])
    out.append(f"  合并后的版本向量：{merged_vv}（每个分量的含义：该节点推进过几次写）")

    verdict = "PASS：三个场景下版本向量都正确，LWW 三处全错" if (ok1 and ok2 and ok3) else "FAIL：需要复核"
    out.append(f"  {verdict}")

    text = "\n".join(out)
    print(text)

    os.makedirs(os.path.join(BASE, "evidence"), exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(BASE, "evidence", f"lww_vs_vv_{ts}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(f"\n已保存 {path}")


if __name__ == "__main__":
    main()
