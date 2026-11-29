"""quorum 参数扫描：W 取 1/2/3，在"三个副本都活着 / 死一个 / 死两个"下各写一次。

这张表就是"W 从 2 改成 1 会失去什么"的答案，不用背结论，看数：
  W 调低 → 写更容易成功（可用性↑），但返回成功时可能只有 1 个副本有数据（一致性↓）
  W 调高 → 数据更安全，但只要活着的副本不够就写不进去（可用性↓）

用法：
  python quorum_scan.py          # 把当前存活情况扫一遍
输出：
  控制台表格 + evidence/quorum_scan_<时间>.txt
"""

import datetime
import os
import time

import requests

PORTS = {"n1": 8001, "n2": 8002, "n3": 8003}
BASE = os.path.dirname(os.path.abspath(__file__))
UID = "scan"


def alive_nodes():
    """当前活着的副本（顺序固定，输出才稳定）。"""
    out = {}
    for name, port in PORTS.items():
        try:
            if requests.get(f"http://127.0.0.1:{port}/debug/health", timeout=1.5).ok:
                out[name] = port
        except Exception:
            pass
    return out


def set_config(nodes, w, r=1):
    """把 W/R 写到每个活着的副本。读用 R=1，避免读不到时干扰观察。"""
    for name, port in nodes.items():
        try:
            requests.post(f"http://127.0.0.1:{port}/admin/config", json={"w": w, "r": r}, timeout=2)
        except Exception:
            pass


def main():
    nodes = alive_nodes()
    alive = len(nodes)
    if "n1" not in nodes:
        print("n1 不可用，无法发起写请求。请先启动 n1。")
        return

    rows = []
    for w in (1, 2, 3):
        set_config(nodes, w)
        msg_id = f"scan-w{w}-{int(time.time() * 1000)}"
        t0 = time.time()
        try:
            r = requests.post(
                f"http://127.0.0.1:8001/cart/{UID}/add",
                json={"item": "i001", "delta": 1, "msg_id": msg_id},
                timeout=20,
            )
            body = r.json()
            rows.append(
                {
                    "w": w,
                    "http": r.status_code,
                    "ack": body.get("ack"),
                    "ok": body.get("ok"),
                    "ms": int((time.time() - t0) * 1000),
                }
            )
        except Exception as e:
            rows.append({"w": w, "http": "-", "ack": "-", "ok": False, "ms": int((time.time() - t0) * 1000),
                         "err": type(e).__name__})

    lines = []
    lines.append(f"quorum scan    {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"alive replicas: {list(nodes)}  ({alive}/3)")
    lines.append("")
    lines.append(f"{'W':<4}{'HTTP':<8}{'ack':<6}{'result':<10}{'ms':<8}")
    lines.append("-" * 40)
    for r in rows:
        res = "OK" if r["ok"] else "FAIL"
        lines.append(f"{r['w']:<4}{r['http']:<8}{str(r['ack']):<6}{res:<10}{r['ms']:<8}")
    lines.append("")
    lines.append("说明：ack = 这次写真正落到几个副本上（含自己）。")
    lines.append("      W=2 时 ack=1 判失败，但本地其实已经写了 —— 这是'失败但可能已生效'的窗口，")
    lines.append("      客户端重试必须带同一个 msg_id 才安全（Step 6 的去重表）。")

    text = "\n".join(lines)
    print(text)

    os.makedirs(os.path.join(BASE, "evidence"), exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(BASE, "evidence", f"quorum_scan_{alive}活_{ts}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(f"\n已保存 {path}")

    # 扫描完恢复默认，免得后面实验带着奇怪参数跑
    set_config(nodes, 2, 2)


if __name__ == "__main__":
    main()
