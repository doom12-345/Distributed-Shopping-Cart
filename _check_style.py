"""交付物体检：顿号与中文引号、残留旧说法、数字一致性。

只扫正文，代码块整段跳过（反引号里的符号与引号属正常代码）。
"""
import os
import re

ROOT = r"D:\study\bingxing"
FILES = [
    "分布式购物车存储实验报告.md",
    "答辩九问_九个故障场景.md",
    "购物车实验_同学A_实验步骤手册.md",
    "README.md",
    "handoff/B_运行与录制手册.md",
    "handoff/A_reply_to_B.md",
]

print("=" * 60)
print("一 顿号与中文引号")
print("=" * 60)
for f in FILES:
    p = os.path.join(ROOT, f)
    lines = open(p, encoding="utf-8").read().splitlines()
    fence = False
    hits = []
    for i, l in enumerate(lines, 1):
        if l.strip().startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        if "、" in l or "“" in l or "”" in l:
            hits.append((i, l.strip()[:70]))
    print(f"{f:34} {len(hits)} 处")
    for i, t in hits[:10]:
        print(f"    {i}: {t}")

print()
print("=" * 60)
print("二 残留旧说法")
print("=" * 60)
STALE = ["未实测", "九张", "八项符合", "只做了设计分析", "15 秒", "b/faults"]
for f in FILES:
    p = os.path.join(ROOT, f)
    txt = open(p, encoding="utf-8").read()
    found = [s for s in STALE if s in txt]
    print(f"{f:34} {found if found else 'clean'}")

print()
print("=" * 60)
print("三 报告与记录表的数字是否一致")
print("=" * 60)
rep = open(os.path.join(ROOT, "分布式购物车存储实验报告.md"), encoding="utf-8").read()
csv_txt = open(os.path.join(ROOT, "实验记录表_九项.csv"), encoding="utf-8-sig").read()
# 记录表里出现的每一个带小数的耗时，都应当能在报告里找到
nums = sorted(set(re.findall(r"\d+\.\d+\s*(?:秒|毫秒)", csv_txt)))
for n in nums:
    key = n.replace(" ", "")
    ok = key in rep or key.replace("毫秒", " 毫秒") in rep or key.replace("秒", " 秒") in rep
    print(("OK  " if ok else "MISS"), n)

print()
print("=" * 60)
print("四 报告里的判定统计")
print("=" * 60)
for pat in ["九项全部完成实测", "符合 9", "十二张", "十个模块", "十二个模块"]:
    print(f"{pat:20} {'在' if pat in rep else '不在'}")
