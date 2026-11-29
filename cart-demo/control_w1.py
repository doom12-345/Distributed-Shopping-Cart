"""对照实验：把 W 从 2 降到 1，同一分区场景会发生什么。

为什么单独跑这一组：
  E2 在 W=2 下写入被拒绝（503），那是正确行为，不算违反。
  如果报告里九项全绿，会显得只跑了成功案例。这一组故意把 W 改成 1，
  让同一个故障暴露代价：写入返回 200，数据却只落在 1 个副本上。
  客户端以为成功了，实际上那台机器一坏，这条记录就没了。

两组对照：
  A 组  W=2 + 分区  → 预期 503，数据不落盘（复现 E2 的结论）
  B 组  W=1 + 分区  → 预期 200，但只有 n1 有数据
  然后杀掉 n1，从 n2 读：读不到。这一步才是违反的实证。

用法：先关掉 start_all.bat 开的三个窗口（8001-8003 必须是空的）
      python control_w1.py
产出：evidence/control_w1_<时间>.txt
      evidence/logs_control_<时间>/n*.log
"""

import datetime
import os
import socket
import subprocess
import sys
import time

from demo_client import CartClient

BASE = os.path.dirname(os.path.abspath(__file__))
EVIDENCE = os.path.join(BASE, "evidence")
PORTS = {"n1": 8001, "n2": 8002, "n3": 8003}
ITEM = "i001"
TS = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
LOGDIR = os.path.join(EVIDENCE, f"logs_control_{TS}")
OUT = os.path.join(EVIDENCE, f"control_w1_{TS}.txt")

LINES = []
PROCS = {}
c = CartClient()


def say(s=""):
    print(s)
    LINES.append(s)


def port_busy(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def start_node(name):
    env = os.environ.copy()
    env["NODE_ID"] = name
    env["PORT"] = str(PORTS[name])
    env["PYTHONIOENCODING"] = "utf-8"
    log = open(os.path.join(LOGDIR, f"{name}.log"), "a", encoding="utf-8", buffering=1)
    p = subprocess.Popen(
        [sys.executable, "node.py"],
        cwd=BASE,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    PROCS[name] = p
    say(f"  [进程] 启动 {name} (pid={p.pid}, port={PORTS[name]})")
    return p


def wait_up(name, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if c.health(name)["ok"]:
            return True
        time.sleep(0.2)
    return False


def kill_node(name):
    p = PROCS.get(name)
    if p and p.poll() is None:
        p.kill()
        try:
            p.wait(timeout=10)
        except Exception:
            pass
    PROCS[name] = None
    say(f"  [进程] {name} 已被强制终止")


def w_of(node):
    """读回节点当前生效的 W，确认配置真的下发了，不靠假设。"""
    http, body, _ = c._req(node, "GET", "/debug/health", timeout=5)
    return body.get("config", {}).get("w")


def main():
    os.makedirs(EVIDENCE, exist_ok=True)
    os.makedirs(LOGDIR, exist_ok=True)

    busy = [p for p in PORTS.values() if port_busy(p)]
    if busy:
        say(f"端口被占用：{busy}")
        say("请先关掉 start_all.bat 开的窗口，再跑这个脚本。")
        return 2

    say("=" * 68)
    say("对照实验  W=1 与 W=2 在同一分区场景下的差别")
    say("=" * 68)
    say(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    say(f"节点：{PORTS}   目标商品：{ITEM}")
    say("")
    say("本实验不追求符合，追求把代价摆出来。两组条件完全相同，只有 W 不同。")
    say("")

    say("启动三个节点…")
    for n in PORTS:
        start_node(n)
    for n in PORTS:
        if not wait_up(n):
            say(f"  {n} 启动失败，退出")
            return 1
    say("三个节点已就绪")
    say("")

    # ---------------------------------------------------------------- A 组
    say("=" * 68)
    say("A 组  W=2 + 分区（复现 E2，预期写入被拒绝）")
    say("=" * 68)
    c.reset()
    c.config(w=2, drop=1.0, push_timeout=2)
    say(f"  配置回读：n1 W={w_of('n1')}  n2 W={w_of('n2')}  n3 W={w_of('n3')}")
    ra = c.add("uc1", ITEM, msg_id="ctl-a-1", node="n1")
    say(f"  [1] 分区中写入：HTTP {ra['http']} ack={ra['ack']} W={ra['w']} items={ra['items']}")
    per_a = {n: c.items_of(c.state(n), "uc1") for n in PORTS}
    say(f"  [2] 三节点各自的数量：{per_a}")
    say("      n2 与 n3 是空的，说明分区真的断了。客户端收到失败，没有把没落盘说成成功。")
    say("")

    # ---------------------------------------------------------------- B 组
    c.config(drop=0.0)
    c.reset()
    say("=" * 68)
    say("B 组  W=1 + 分区（预期写入成功，但只有 1 份）")
    say("=" * 68)
    c.config(w=1, drop=1.0, push_timeout=2)
    say(f"  配置回读：n1 W={w_of('n1')}  n2 W={w_of('n2')}  n3 W={w_of('n3')}")
    rb = c.add("uc2", ITEM, msg_id="ctl-b-1", node="n1")
    say(f"  [1] 分区中写入：HTTP {rb['http']} ack={rb['ack']} W={rb['w']} items={rb['items']}")
    per_b = {n: c.items_of(c.state(n), "uc2") for n in PORTS}
    say(f"  [2] 三节点各自的数量：{per_b}")
    say("      ack 只有 1，但 W 也是 1，所以判定通过。客户端被告知写入成功。")
    say("")

    say("  [3] 撤销分区。n2 与 n3 仍然没有数据，唯一副本还在 n1 上")
    c.config(drop=0.0)
    say(f"      n2 探活：{c.health('n2')['ok']}   n3 探活：{c.health('n3')['ok']}")
    say("")

    say("  [4] 杀掉 n1 进程。这份数据的唯一载体就是这台机器的磁盘")
    kill_node("n1")
    say(f"      n1 探活：{c.health('n1')['ok']}")
    rd = c.read("uc2", node="n2")
    say(f"      从 n2 读：items={rd['items']} sources={rd['sources']} quorum_ok={rd['quorum_ok']}")
    say("      读凑齐了 2 份，两份都是空的。客户端刚才拿到过 200，现在数据不存在了。")
    say("")

    say("  [5] 重启 n1，看数据还在不在")
    start_node("n1")
    wait_up("n1")
    say(f"      重启后 n1 本地：{c.items_of(c.state('n1'), 'uc2')}（WAL 重放带了回来）")
    rd2 = c.read("uc2", node="n2")
    say(f"      再从 n2 读：items={rd2['items']} repaired={rd2['repaired']}")
    say("")
    say("  读法：重启能救回来，是因为磁盘还在，WAL 重放了那一条。")
    say("        换句话说，这条记录的全部安全边界就是 n1 的这块磁盘。")
    say("        磁盘损坏或整机报废，这份数据就永久丢失，重启也救不回来。")
    say("        W=1 的 200 只承诺一个副本，不承诺冗余。")
    say("")

    # ---------------------------------------------------------------- 收尾
    c.config(w=2, drop=0.0)
    c.reset()

    a_ok = ra["http"] == 503 and ra["ack"] == 1
    b_ok = rb["http"] == 200 and rb["ack"] == 1 and per_b["n1"] == {ITEM: 1}
    lost = rd["items"] == {} and rd["quorum_ok"] is True
    verdict = "违反（持久性目标）" if (a_ok and b_ok and lost) else "偏差"

    say("=" * 68)
    say("汇总")
    say("=" * 68)
    say(f"  A 组 W=2：HTTP {ra['http']}  ack={ra['ack']}  数据分布 {per_a}")
    say(f"  B 组 W=1：HTTP {rb['http']}  ack={rb['ack']}  数据分布 {per_b}")
    say(f"  杀掉唯一副本后从 n2 读：items={rd['items']}  （空 = 数据已经不可用）")
    say("")
    say(f"  判定：{verdict}")
    say("")
    say("  一句话结论：W=2 的写入失败不是缺陷，是它在拒绝一个不安全的成功。")
    say("             把 W 降到 1，失败消失了，代价是同一次故障下数据从 3 份变成 1 份，")
    say("             客户端拿到的 200 与数据的实际安全程度不再对应。")
    say("")
    say(f"  证据文件：{OUT}")
    say(f"  节点日志：{LOGDIR}")
    return 0 if verdict.startswith("违反") else 3


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        for n in list(PROCS):
            p = PROCS.get(n)
            if p and p.poll() is None:
                p.kill()
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(LINES) + "\n")
        print(f"\n已写入 {OUT}")
        sys.exit(code)
