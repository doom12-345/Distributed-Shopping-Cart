"""版本向量演示（给 PPT 截图用）

运行：python vv_demo.py

输出四种判定结果，可以直接截图放进幻灯片，
用来回答"两个客户端同时改，系统怎么知道谁对"。
"""

from vv import vv_compare, vv_merge

CASES = [
    ({"n1": 1}, {"n1": 2}, "正常递增：后写的更新"),
    ({"n1": 1, "n2": 1}, {"n1": 1}, "包含关系：A 见过 B 的全部更新"),
    ({"n1": 2, "n2": 1}, {"n1": 1, "n2": 2}, "并发：两人同时改，谁也不包含谁"),
    ({"n1": 1}, {"n1": 1, "n2": 1}, "缺分量：n2 视为 0，所以 A 更旧"),
    ({"n1": 1}, {"n1": 1}, "完全相同：已经收敛"),
]


def build():
    lines = []
    lines.append(f"{'A':<22}{'B':<22}{'判定'}")
    lines.append("-" * 52)
    for a, b, _ in CASES:
        lines.append(f"{str(a):<22}{str(b):<22}{vv_compare(a, b)}")

    lines.append("")
    lines.append("判定说明")
    for i, (_, _, note) in enumerate(CASES, 1):
        lines.append(f"  [{i}] {note}")

    merged = vv_merge({"n1": 2, "n2": 1}, {"n1": 1, "n2": 2})
    lines.append("")
    lines.append(f"并发合并后: {merged}  <- 逐分量取最大，两条历史都记住")
    return "\n".join(lines)


if __name__ == "__main__":
    print(build())
