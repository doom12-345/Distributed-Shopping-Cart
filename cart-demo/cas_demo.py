"""并发 CAS 演示：两个客户端同时改同一个购物车，一个成功、一个被拒。

这个脚本就是"两客户端同时 CAS"那个 topic 的可重复证据：
  1. 先把购物车做成 1 件
  2. 两个线程同时发出 CAS（都以为当前是 1，各加 1 件）
  3. 一个拿到 200，另一个拿到 409
  4. 最终数量必须是 2 —— 如果是 4，说明两个都写成功了，CAS 没起作用

为什么第二个客户端故意选"非归属节点"：
  CAS 只在归属节点上裁决，所以从别的节点发必须能被正确转发。
  如果只从归属节点测，转发这条路根本没被走过。

用法：
  python cas_demo.py            # 默认 uid=u001
  python cas_demo.py u007       # 指定 uid
输出：
  控制台表格 + evidence/cas_<uid>_<时间>.txt
"""

import datetime
import os
import sys
import threading

import requests

import replica

PORTS = {"n1": 8001, "n2": 8002, "n3": 8003}
BASE = os.path.dirname(os.path.abspath(__file__))
UID = sys.argv[1] if len(sys.argv) > 1 else "u001"
ITEM = "i001"


def reset_all():
    for p in PORTS.values():
        try:
            requests.post(f"http://127.0.0.1:{p}/admin/reset", timeout=5)
        except Exception:
            pass


def add(port, delta, msg_id):
    return requests.post(
        f"http://127.0.0.1:{port}/cart/{UID}/add",
        json={"item": ITEM, "delta": delta, "msg_id": msg_id},
        timeout=15,
    ).json()


def read_items(port):
    return requests.get(f"http://127.0.0.1:{port}/cart/{UID}", timeout=5).json()["items"].get(ITEM, 0)


def main():
    owner = replica.owner_of(UID)
    other = next(n for n in PORTS if n != owner)
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    say(f"concurrent CAS demo   {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    say(f"uid={UID}  item={ITEM}  owner={owner}（CAS 裁决者）  second_client={other}（非归属，测转发）")
    say("")

    reset_all()
    init = add(PORTS[owner], 1, f"cas-demo-init-{UID}")
    say(f"[1] 初始加购 1 件 -> items={init['items']} ack={init['ack']}")
    before = read_items(PORTS[owner])
    say(f"[2] 两个客户端看到的当前数量：{before}")
    say("")

    res = []
    barrier = threading.Barrier(2)

    def worker(node, tag):
        barrier.wait()          # 卡住两个线程，让它们尽可能同时发出
        r = requests.post(
            f"http://127.0.0.1:{PORTS[node]}/cart/{UID}/cas",
            json={"item": ITEM, "expect": before, "delta": 1, "msg_id": f"cas-demo-{tag}-{UID}"},
            timeout=20,
        )
        b = r.json()
        res.append((tag, node, r.status_code, b))

    ths = [
        threading.Thread(target=worker, args=(owner, "A")),
        threading.Thread(target=worker, args=(other, "B")),
    ]
    for t in ths:
        t.start()
    for t in ths:
        t.join()

    say("[3] 两个客户端同时 CAS（都期望 " + str(before) + "，各加 1）")
    for tag, node, code, b in sorted(res):
        if code == 200:
            desc = f"OK   {b.get('from')} -> {b.get('to')}  ack={b.get('ack')}"
        else:
            desc = f"HTTP {code}  reason={b.get('reason')}  actual={b.get('actual')}"
        fwd = f"  forwarded_by={b.get('forwarded_by')}" if b.get("forwarded_by") else ""
        say(f"    客户端{tag} via {node}: {desc}{fwd}")
    say("")

    finals = {n: read_items(p) for n, p in PORTS.items()}
    ok_count = sum(1 for _, _, c, _ in res if c == 200)
    say(f"[4] 三节点最终数量：{finals}")
    say(f"    成功数={ok_count}  期望=1（另一个必须被拒）")

    expect_final = before + 1
    if ok_count == 1 and all(v == expect_final for v in finals.values()):
        verdict = f"PASS：只成功一个，最终 {expect_final} 件，三节点一致"
    elif ok_count == 2:
        verdict = "FAIL：两个都成功了，等于没有 CAS（数量被加了两次）"
    else:
        verdict = "FAIL：三节点最终数量不一致或成功数异常"
    say("")
    say(f"[结论] {verdict}")

    os.makedirs(os.path.join(BASE, "evidence"), exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(BASE, "evidence", f"cas_{UID}_{ts}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\n已保存 {path}")
    print(f"判定：{verdict}")


if __name__ == "__main__":
    main()
