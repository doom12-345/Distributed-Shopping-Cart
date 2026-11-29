"""故障注入演示：一条命令跑完六个注入场景，每个场景给 PASS/FAIL。

这六个场景对应老师那 9 个 topic 里能在这套代码上做实验的部分：

  S1 延迟 6 秒 + 超时 2 秒   → 写入返回 503（"没等够"，不是"系统坏了"）
  S2 乱序（先慢后快两条写）  → 最终仍是 2 件，旧消息被 stale 丢弃
  S3 同一条消息重复发 3 次   → 只生效 1 次（msg_id 去重）
  S4 丢包 100%（完全隔离）    → 全部写入失败，failed 里标 dropped
  S5 进程卡死 5 秒           → ack=2 仍成功，而 health 立刻返回（活着但答不上话）
  S6 时钟拨快 60 秒          → 判定一点不变（对比见 lww_vs_vv.py）

前置：三个节点已经起来（双击 run\\start_all.bat）。
用法：python fault_demo.py
输出：控制台 + evidence/fault_<时间>.txt（可直接贴进报告）

一个容易误判的地方：注入必须下发给三个节点。
  /admin/config 只对收到请求的那一个节点生效，只发 n1 会导致三节点行为不一致。
"""

import datetime
import json
import os
import threading
import time

import requests

PORTS = {"n1": 8001, "n2": 8002, "n3": 8003}
BASE = os.path.dirname(os.path.abspath(__file__))
ITEM = "i001"

LINES = []
RESULTS = []


def say(s=""):
    print(s)
    LINES.append(s)


def reset_all():
    for p in PORTS.values():
        try:
            requests.post(f"http://127.0.0.1:{p}/admin/reset", timeout=10)
        except Exception:
            pass


def cfg(**kv):
    """把注入参数下发到三个节点。"""
    ok = True
    for name, p in PORTS.items():
        try:
            r = requests.post(f"http://127.0.0.1:{p}/admin/config", json=kv, timeout=10)
            if r.status_code != 200:
                ok = False
                say(f"    [警告] {name} 设置参数失败：{r.status_code} {r.text[:80]}")
        except Exception as e:
            ok = False
            say(f"    [警告] {name} 设置参数异常：{type(e).__name__}")
    return ok


def cfg_node(node, **kv):
    p = PORTS[node]
    return requests.post(f"http://127.0.0.1:{p}/admin/config", json=kv, timeout=10).json()


def add(uid, mid, port=8001, item=ITEM):
    t0 = time.time()
    r = requests.post(
        f"http://127.0.0.1:{port}/cart/{uid}/add",
        json={"item": item, "delta": 1, "msg_id": mid},
        timeout=60,
    )
    return r.status_code, r.json(), time.time() - t0


def raw_state(port):
    return requests.get(f"http://127.0.0.1:{port}/debug/state", timeout=30).json()


def seen(port):
    return requests.get(f"http://127.0.0.1:{port}/debug/seen", timeout=10).json()


def last_ts(node, uid):
    """从该节点的 WAL 里找 uid 最后一条记录的时间戳。"""
    path = os.path.join(BASE, "data", f"{node}.log")
    if not os.path.exists(path):
        return None
    found = None
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("uid") == uid:
                found = rec.get("ts")
    return found


def record(name, ok, detail):
    RESULTS.append((name, "PASS" if ok else "FAIL", detail))


# ---------------------------------------------------------------- 场景
def s1_delay():
    say("=" * 66)
    say("S1  延迟 6 秒 + 超时 2 秒：写入会失败 —— 但那是没等够，不是坏了")
    say("=" * 66)
    reset_all()
    cfg(delay=6, jitter=0, push_timeout=2)

    code, b, el = add("f1", "d-1")
    say(f"  [1] 延迟 6s / 超时 2s  → HTTP {code}  ack={b.get('ack')}  "
        f"failed={[f.get('error') for f in b.get('failed', [])]}  耗时 {el:.1f}s")
    ok1 = code == 503 and b.get("reason") == "quorum_not_reached"

    cfg(push_timeout=20)
    code2, b2, el2 = add("f1", "d-2")
    say(f"  [2] 只把超时改成 20s    → HTTP {code2}  ack={b2.get('ack')}  "
        f"items={b2.get('items')}  耗时 {el2:.1f}s")
    ok2 = code2 == 200 and b2.get("ack") == 3

    say("  [3] 等第一条的接收方睡完（它其实会写进去）…")
    time.sleep(8)
    per = {n: raw_state(p)["store"].get("f1", {}).get("cnt", {}) for n, p in PORTS.items()}
    all_two = all(sum(v.get(ITEM, {}).values()) == 2 for v in per.values())
    say(f"      三节点计数：{per}")
    say(f"      结论：第一次虽然返回 503，但它最终也落盘了 —— 超时 ≠ 没写")
    say(f"      三节点是否都收敛到 2 件：{all_two}")
    say("")
    record("S1 延迟导致超时", ok1 and ok2 and all_two,
           "延迟 > 超时 → 503；调大超时 → ack=3；超时的那次最终仍落盘")
    say("")


def s2_reorder():
    say("=" * 66)
    say("S2  乱序：先发一条慢的、再发一条快的，旧消息应该被丢弃")
    say("=" * 66)
    reset_all()
    cfg(delay=6, jitter=0, push_timeout=2)

    slow_holder = {}

    def slow_send():
        # 这条的两个推送都要在接收方睡 6 秒，所以 n1 会在 2 秒时放弃、4 秒时判失败
        slow_holder["r"] = add("f2", "ooo-1")

    t = threading.Thread(target=slow_send)
    t.start()
    # 关键时序：必须等第一条的两个推送都已经"发出去了"再改配置。
    # 推送是串行的（先 n2 再 n3），n3 大约在第 2 秒才收到，所以这里等 2.6 秒。
    # 改早了会出现"第二个对端没睡"，第一条反而变成 200 —— 现象和说明对不上。
    time.sleep(2.6)
    cfg(delay=0)

    code, b, el = add("f2", "ooo-2")
    say(f"  [1] 第二条（快）→ HTTP {code} ack={b.get('ack')} items={b.get('items')} 耗时 {el:.1f}s")
    t.join()
    scode, sb, sel = slow_holder["r"]
    say(f"  [2] 第一条（慢）→ HTTP {scode} ack={sb.get('ack')} 耗时 {sel:.1f}s —— 两个对端都超时")

    say("  [3] 但接收方还在睡，睡完才处理。等它们醒…")
    time.sleep(8)
    per = {n: raw_state(p)["store"].get("f2", {}).get("cnt", {}) for n, p in PORTS.items()}
    say(f"      三节点计数：{per}")
    vv = {n: raw_state(p)["store"].get("f2", {}).get("vv", {}) for n, p in PORTS.items()}
    say(f"      三节点版本：{vv}")
    ok = all(sum(v.get(ITEM, {}).values()) == 2 for v in per.values()) and scode == 503
    say("      结论：第一条虽然被客户端判成失败，但它到达时 vv 已经比副本上的旧，")
    say("            于是被 stale 丢弃 —— 数据没有回退，最终仍是 2 件。")
    say("      证据：去看 n2 / n3 窗口，应出现一行 STALE（收到旧版本，丢弃）")
    say("")
    record("S2 乱序到达", ok, "先慢后快两条写，慢的那条被判失败且到达后被 stale 丢弃，最终 2 件")
    say("")


def s3_duplicate():
    say("=" * 66)
    say("S3  同一条消息重复发 3 次：只能生效 1 次")
    say("=" * 66)
    reset_all()
    cfg(dup=3)
    code, b, el = add("f3", "dup-1")
    say(f"  [1] 一条加购，内部每条消息重复发 3 次 → HTTP {code} ack={b.get('ack')} items={b.get('items')}")
    per = {n: raw_state(p)["store"].get("f3", {}).get("cnt", {}) for n, p in PORTS.items()}
    say(f"  [2] 三节点计数：{per}")
    seen_cnt = {n: seen(p)["count"] for n, p in PORTS.items()}
    say(f"  [3] 三节点去重表条数：{seen_cnt}（每个 msg_id 只占一条）")
    ok = all(sum(v.get(ITEM, {}).values()) == 1 for v in per.values()) and all(
        c == 1 for c in seen_cnt.values()
    )
    say("      结论：重复到达没有重复生效 —— 这就是 msg_id 去重表的作用")
    say("")
    record("S3 消息重复发送", ok, "发 3 次只生效 1 次，三节点去重表各 1 条")
    say("")


def s4_drop():
    say("=" * 66)
    say("S4  丢包 100%（等价于完全隔离）：写入必须明确失败，不能假装成功")
    say("=" * 66)
    reset_all()
    cfg(drop=1.0, push_timeout=2)
    codes = []
    for i in range(3):
        code, b, el = add("f4", f"drop-{i}")
        errs = sorted({f.get("error") for f in b.get("failed", [])})
        codes.append(code)
        say(f"  第{i+1}次 → HTTP {code} ack={b.get('ack')} failed={errs}")
    ok = all(c == 503 for c in codes)
    say("      结论：推送全被丢掉，ack 只有自己 1 个，如实返回 503")
    say("      注：把 drop 调成 0.5 就是随机丢包，成功率会落在两者之间")
    say("")
    record("S4 丢包/分区", ok, "drop=1 时三次写入全部 503，failed 标 dropped")
    say("")


def s5_pause():
    say("=" * 66)
    say("S5  进程卡死 5 秒：它还活着，但答不上话")
    say("=" * 66)
    reset_all()
    cfg(push_timeout=2)
    cfg_node("n3", pause=5)

    t0 = time.time()
    h = requests.get(f"http://127.0.0.1:{PORTS['n3']}/debug/health", timeout=10).json()
    health_el = time.time() - t0
    say(f"  [1] n3 的 health：alive={h['alive']} ready={h['ready']}  耗时 {health_el:.2f}s")

    t0 = time.time()
    try:
        requests.get(f"http://127.0.0.1:{PORTS['n3']}/internal/cart/f5", timeout=15)
        internal_el = time.time() - t0
    except Exception:
        internal_el = 15.0
    say(f"  [2] n3 的内部接口：耗时 {internal_el:.2f}s（被注入的 5 秒挂住了）")

    code, b, el = add("f5", "pause-1")
    say(f"  [3] 从 n1 加购 → HTTP {code} ack={b.get('ack')} failed={[f.get('error') for f in b.get('failed', [])]}")
    ok = code == 200 and b.get("ack") == 2 and health_el < 1.5 and internal_el >= 4.0
    say("      结论：n3 卡住 → 只有 2 个确认（刚好够 W=2），写入仍然成功；")
    say("            而它的 health 一直在痛快地回 true —— 这个组合最容易误判成\"它还健康\"")
    cfg_node("n3", pause=0)
    say("")
    record("S5 进程卡死", ok, "ack=2 写入成功，health 0.x 秒返回，内部接口被挂住 5 秒")
    say("")


def s6_clock():
    say("=" * 66)
    say("S6  把 n2 的时钟倒退 60 秒：判定结果一个字都不变")
    say("=" * 66)
    reset_all()
    cfg_node("n2", clock_offset=-60)

    code, b, el = add("f6", "clock-1", port=PORTS["n2"])
    say(f"  [1] 从 n2（时钟 -60s）加购 → HTTP {code} ack={b.get('ack')} vv={b.get('vv')}")

    ts1, ts2 = last_ts("n1", "f6"), last_ts("n2", "f6")
    if ts1 and ts2:
        say(f"  [2] 同一条数据在两边 WAL 里的时间戳：n1={ts1:.1f}  n2={ts2:.1f}  差 {ts2 - ts1:.1f}s")

    # 给 n2 发一条"旧版本"消息：vv 为空，比它现在的 {n2:1} 旧
    r = requests.post(
        f"http://127.0.0.1:{PORTS['n2']}/internal/replicate",
        json={"uid": "f6", "cnt": {ITEM: {"n1": 5}}, "vv": {}, "msg_id": "old-msg-1"},
        timeout=15,
    ).json()
    say(f"  [3] 给 n2 发一条 vv={{}} 的旧消息（里面写着 n1 加了 5 件）：")
    say(f"      → applied={r.get('applied')} reason={r.get('reason')} cmp={r.get('cmp')}")
    after = raw_state(PORTS["n2"])["store"]["f6"]["cnt"]
    say(f"      → n2 现在的计数：{after}（那 5 件没有被写进来）")

    ok = (
        r.get("applied") is False
        and r.get("reason") == "stale"
        and ts1 is not None
        and ts2 is not None
        and -65 <= (ts2 - ts1) <= -55
    )
    say("      结论：时钟差了 60 秒，n2 依然按版本向量把旧消息判成 stale 丢弃。")
    say("            想知道\"如果当初用时间戳会怎样\"，跑 python lww_vs_vv.py")
    cfg_node("n2", clock_offset=0)
    say("")
    record("S6 时钟偏移", ok, "ts 倒退约 60s，但旧消息仍按 vv 判为 stale 丢弃")
    say("")


def main():
    say(f"fault injection demo   {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    say(f"节点：{ {n: p for n, p in PORTS.items()} }   目标商品：{ITEM}")
    say("")
    try:
        s1_delay()
        s2_reorder()
        s3_duplicate()
        s4_drop()
        s5_pause()
        s6_clock()
    finally:
        reset_all()
        say("已复位：数据、去重表、全部注入开关")

    say("=" * 66)
    say("汇总")
    say("=" * 66)
    for name, res, detail in RESULTS:
        say(f"  {res:<5}{name:<18}{detail}")
    passed = sum(1 for _, r, _ in RESULTS if r == "PASS")
    say("")
    say(f"  {passed}/{len(RESULTS)} 通过")

    os.makedirs(os.path.join(BASE, "evidence"), exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(BASE, "evidence", f"fault_{ts}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(LINES) + "\n")
    print(f"\n已保存 {path}")


if __name__ == "__main__":
    main()
