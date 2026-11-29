"""消息重复投递演示：同一条 msg_id 连发 3 次，购物车里只能多 1 件。

对应老师清单里的两条：
  - "分区期间消息重发 3 次"
  - "写入成功但响应丢失，客户端重试"

用法：
  python dedupe_demo.py          # 默认 uid=u001
输出：
  控制台表格 + evidence/dedupe_<uid>_<时间>.txt
"""

import datetime
import os
import sys

import requests

PORTS = {"n1": 8001, "n2": 8002, "n3": 8003}
BASE = os.path.dirname(os.path.abspath(__file__))
UID = sys.argv[1] if len(sys.argv) > 1 else "u001"
ITEM = "i001"
TIMES = 3


def main():
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    for p in PORTS.values():
        try:
            requests.post(f"http://127.0.0.1:{p}/admin/reset", timeout=5)
        except Exception:
            pass

    say(f"duplicate delivery demo   {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    say(f"uid={UID}  item={ITEM}  同一 msg_id 发 {TIMES} 次")
    say("")

    msg_id = f"dup-{UID}-001"
    rows = []
    for i in range(1, TIMES + 1):
        r = requests.post(
            f"http://127.0.0.1:8001/cart/{UID}/add",
            json={"item": ITEM, "delta": 1, "msg_id": msg_id},
            timeout=15,
        )
        b = r.json()
        rows.append((i, r.status_code, b.get("dedup", False), b.get("ack"), b.get("items", {}).get(ITEM, 0)))
        flag = "重复，已忽略" if b.get("dedup") else "首次，真正写入"
        say(f"[{i}] HTTP {r.status_code}  数量={b.get('items', {}).get(ITEM, 0)}  ack={b.get('ack')}  {flag}")

    say("")
    say("[去重表] 每个节点各自记住了哪些 msg_id")
    for name, p in PORTS.items():
        s = requests.get(f"http://127.0.0.1:{p}/debug/seen", timeout=5).json()
        say(f"    {name}: count={s['count']}  ids={list(s['recent'])}")

    say("")
    say("[最终数量] 三节点应都是 1 件")
    finals = {}
    for name, p in PORTS.items():
        c = requests.get(f"http://127.0.0.1:{p}/cart/{UID}", timeout=5).json()
        finals[name] = c["items"].get(ITEM, 0)
        say(f"    {name}: {c['items']} vv={c['vv']}")

    ok = all(v == 1 for v in finals.values()) and rows[0][2] is False and all(r[2] for r in rows[1:])
    verdict = (
        "PASS：只有第一次生效，后两次被去重挡住，最终 1 件"
        if ok
        else "FAIL：重复消息被当真了，数量不等于 1 —— 去重没生效"
    )
    say("")
    say(f"[结论] {verdict}")

    os.makedirs(os.path.join(BASE, "evidence"), exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(BASE, "evidence", f"dedupe_{UID}_{ts}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\n已保存 {path}")
    print(f"判定：{verdict}")


if __name__ == "__main__":
    main()
