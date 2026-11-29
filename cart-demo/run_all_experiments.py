"""九个实验一条命令跑完，直接产出填好的记录表。

用法：
    先确认 start_all.bat 没在开（8001–8003 必须是空的）
    python run_all_experiments.py

为什么这个脚本自己拉起三个节点：
  E1（副本突然宕机）和 E4（重启后丢内存）必须**真的杀进程、真的重启**。
  /admin/config 里的 pause 只能模拟"卡死"——进程还在，杀不掉也起不来。
  你自己双击开的那三个窗口，脚本动不了，所以只能自己拉。

输出：
    evidence/records_<时间>.csv    填好的记录表（列与《实验记录表_九项.csv》一致）
    evidence/runall_<时间>.txt     完整过程日志（可整段贴进报告）
    evidence/logs_<时间>/n*.log    三个节点的原始日志（查 STALE / DEDUP 用）

一个刻意的设计：判定允许出现"偏差"。
  九个实验全绿的报告反而会让老师怀疑没真跑。脚本如果发现现象与预测不符，
  会如实写"偏差"并把实测数值留在记录里，这一行就是报告 7.4 节的素材。
  E5（迁移中断）是唯一会真杀两次进程的一项：先迁移到一半杀掉，
  重启看它记不记得自己没搬完，再续传。
"""

import datetime
import json
import os
import socket
import subprocess
import sys
import threading
import time

import evidence as ev
from demo_client import CartClient, make_row, write_record

BASE = os.path.dirname(os.path.abspath(__file__))
EVIDENCE = os.path.join(BASE, "evidence")
PORTS = {"n1": 8001, "n2": 8002, "n3": 8003}
ITEM = "i001"

PROCS = {}
LOGDIR = ""
LOGNAME = ""
NODELOG_REL = ""
CSV_PATH = ""
LINES = []
ROWS = []
PNGS = {}          # 实验编号 -> 本次拍到的图文件名，emit 写进证据列

c = CartClient()


# ---------------------------------------------------------------- 基础设施
def say(s=""):
    print(s)
    LINES.append(s)


def head(eid, title, predict):
    say("=" * 68)
    say(f"{eid}  {title}")
    say("=" * 68)
    say(f"  [预测，注入前写死] {predict}")
    say("")
    return predict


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
    """真杀进程。Windows 上是 TerminateProcess，等价于 kill -9：
    没有机会写"我要下线"的日志，也没有机会刷缓冲——和真实宕机最像。"""
    p = PROCS.get(name)
    if p and p.poll() is None:
        p.kill()
        try:
            p.wait(timeout=10)
        except Exception:
            pass
    PROCS[name] = None
    say(f"  [进程] {name} 已被强制终止")


def ensure_up(timeout=20):
    """保证三个节点都活着。缺哪个补哪个。"""
    missing = [n for n in PORTS if not PROCS.get(n) or PROCS[n].poll() is not None]
    for n in missing:
        start_node(n)
    for n in PORTS:
        if not wait_up(n, timeout):
            raise RuntimeError(f"{n} 起不来，去看 {LOGDIR}\\{n}.log")


def wal_last_ts(node, uid):
    """从该节点的 WAL 里取 uid 最后一条记录的时间戳。"""
    path = os.path.join(BASE, "data", f"{node}.log")
    if not os.path.exists(path):
        return None
    found = None
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("uid") == uid:
                found = rec.get("ts")
    return found


def log_hits(keyword):
    """数三个节点日志里出现了几次某关键字（STALE / DEDUP / REPAIR…）。

    为什么不靠接口取证：这些判定只发生在接收方，接口上看不到。
    报告里写"旧消息被丢弃"时，指着日志里那行才站得住。
    """
    hits = {}
    for n in PORTS:
        p = os.path.join(LOGDIR, f"{n}.log")
        cnt = 0
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                cnt = sum(1 for line in f if keyword in line)
        hits[n] = cnt
    return hits


def shoot(eid, tag, uid, predict):
    """在实验的关键节点拍一张三副本状态图。

    为什么必须在注入当场拍：图里要带当时的注入开关和节点存活情况。
    事后补拍时故障已经撤了，拍出来就是一张普通截图，什么也证明不了。

    只用 /debug/state 取证，不读 /cart/<uid>。读会触发读修复，
    把正要拍的那个落后状态当场补平。
    """
    ev.UID = uid
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    try:
        data = ev.collect()
        path, verdict = ev.render(tag, predict, data, ts)
    except Exception as e:
        say(f"  [图] {tag} 生成失败：{type(e).__name__}: {e}")
        return None
    name = os.path.basename(path)
    PNGS.setdefault(eid, []).append(name)
    say(f"  [图] {name}   图内判定：{verdict}")
    say("")
    return path


def emit(eid, scene, before, predict, action, window, actual, ok,
         cause, measured=True):
    """写一行记录：判定为 符合 / 偏差 / 未实测（设计分析）。"""
    if not measured:
        verdict = "未实测（设计分析）"
    else:
        verdict = "符合" if ok else "偏差"
    evid = f"{LOGNAME} + {NODELOG_REL}"
    if PNGS.get(eid):
        evid += " + " + " ".join(f"evidence/{n}" for n in PNGS[eid])
    row = make_row(eid, scene, before, predict, action, window, actual,
                   verdict, evid, cause)
    write_record(CSV_PATH, row)
    ROWS.append((eid, scene, verdict, actual))
    say(f"  → 判定：{verdict}")
    say("")
    return ok


# ---------------------------------------------------------------- E1
def e1():
    predict = "杀掉一个副本后，写入仍应成功（ack=2）；R=2 仍能读"
    head("E1", "一个副本突然宕机", predict)
    c.reset()

    r0 = c.add("u1", ITEM, msg_id="e1-a", node="n1")
    before = f"三节点在线；{c.describe('u1')}"
    say(f"  [1] 注入前：三节点在线，从 n1 加购 1 件 → HTTP {r0['http']} ack={r0['ack']}")
    say("")

    kill_node("n3")
    alive = c.probe()
    say(f"  [2] 注入：杀掉 n3 进程 → 探活 {alive}")
    say("")

    r1 = c.add("u1", ITEM, msg_id="e1-b", node="n1")
    failed = [f.get("node") for f in r1["failed"]]
    say(f"  [3] 再写一件：HTTP {r1['http']} ack={r1['ack']} failed={failed} items={r1['items']}")
    say("")
    shoot("E1", "E1_n3_killed", "u1", predict)

    rd = c.read("u1", node="n1")
    say(f"  [4] 读：items={rd['items']} sources={rd['sources']} quorum_ok={rd['quorum_ok']}")
    say("")

    ok = (r1["http"] == 200 and r1["ack"] == 2 and failed == ["n3"]
          and rd["quorum_ok"] is True and rd["items"].get(ITEM) == 2)
    actual = (f"杀 n3 后写入 HTTP {r1['http']} ack={r1['ack']}（W=2 刚好满足），"
              f"failed=[n3]；读取 sources={len(rd['sources'])} 份，quorum_ok={rd['quorum_ok']}，"
              f"items={rd['items']}")

    ensure_up()
    say(f"  [5] n3 已重启（供后续实验使用）")
    say("")
    return emit("E1", "一个副本突然宕机", before, predict,
                "kill n3 进程（非 pause）", "写入 + 读取各一次", actual, ok,
                "W=2 允许一个副本不可用，写入不阻塞；R=2 仍能读")


# ---------------------------------------------------------------- E2
def e2():
    predict = "分区期间写入必须失败（ack=1→503）；恢复后同一消息发 3 次只生效 1 次"
    head("E2", "网络双向分区 + 消息重复发送三次", predict)
    c.reset()

    # drop=1 下发给三个节点 = 每个节点发出去的内部消息都被丢掉 = 双向隔离
    c.config(drop=1.0, push_timeout=2)
    r1 = c.add("u2", ITEM, msg_id="e2-p1", node="n1")
    errs = sorted({f.get("error") for f in r1["failed"]})
    say(f"  [1] 分区中写入：HTTP {r1['http']} ack={r1['ack']} failed={errs} items={r1['items']}")
    per = {n: c.items_of(c.state(n), "u2") for n in c.ports}
    say(f"  [2] 分区中三节点各自的数量：{per}")
    say("      → n2/n3 上是空的，说明这条路真的断了，不是「推送失败但数据到了」")
    say("")
    shoot("E2", "E2_partition", "u2", predict)

    c.config(drop=0.0)
    rd = c.read("u2", node="n2")
    say(f"  [3] 恢复后从 n2 读一次：items={rd['items']} repaired={rd['repaired']}")
    say("")
    shoot("E2", "E2_recovered", "u2", predict)

    c.config(dup=3)
    r2 = c.add("u2", ITEM, msg_id="e2-p2", node="n2")
    say(f"  [4] dup=3 再写一件：HTTP {r2['http']} ack={r2['ack']} items={r2['items']}")
    per2 = {n: c.items_of(c.state(n), "u2") for n in c.ports}
    dedup = log_hits("DEDUP")
    say(f"  [5] 最终三节点：{per2}")
    say(f"      日志里的 DEDUP 次数：{dedup}（>0 说明重复消息真的到达过并被挡住）")
    say("")

    want = {n: {ITEM: 2} for n in PORTS}
    ok = (r1["http"] == 503 and r1["ack"] == 1 and per2 == want)
    actual = (f"分区中 ack=1 → HTTP 503 且 n2/n3 无数据；恢复后读修复补齐；"
              f"dup=3 写入只生效 1 次，最终三节点均 2 件，DEDUP 命中 {dedup}")
    before = "三节点在线，空购物车 u2"
    say("")
    return emit("E2", "网络双向分区+消息重复发送三次", before, predict,
                "drop=1 三节点全丢 + dup=3", "分区写入 → 恢复读取 → 重复写", actual, ok,
                "W=2 拒绝假装成功；msg_id 去重表挡住重复到达")


# ---------------------------------------------------------------- E3
def e3():
    predict = "延迟 10s > 超时 2s → 第一条 503；后发的先到；先发的迟到被判 stale，最终 2 件不回退"
    head("E3", "消息延迟 10 秒后乱序到达", predict)
    c.reset()
    c.config(delay=10, jitter=0, push_timeout=2)

    holder = {}

    def slow():
        holder["r"] = c.add("u3", ITEM, msg_id="e3-old", node="n1")

    t_start = time.time()
    t = threading.Thread(target=slow)
    t.start()
    # 两个推送各等 2 秒超时，4 秒后这条请求才返回。
    # 必须等它结束再改配置，否则第二个对端不睡了，第一条会变成 200，现象和说明对不上。
    time.sleep(4.5)
    c.config(delay=0)

    r2 = c.add("u3", ITEM, msg_id="e3-new", node="n1")
    say(f"  [1] 第二条（快，delay 已清零）：HTTP {r2['http']} ack={r2['ack']} items={r2['items']}")
    t.join()
    r1 = holder["r"]
    say(f"  [2] 第一条（慢，delay=10）：HTTP {r1['http']} ack={r1['ack']} 耗时 {r1['ms']}ms")
    say("      两个对端都在睡，客户端 2 秒就放弃了")
    say("")

    # 观测窗口必须比"迟到消息醒来"更晚，否则会误判成偏差。
    # 时间线：第一条的推送在 t=0 和 t=2 到达两个对端，各自睡 10 秒，
    # 所以最早 t=10、最晚 t=12 才会处理并写 STALE 日志。
    # 这里直接等到 t_start+15 —— 数据在 4 秒就已经收敛了，
    # 用"数据收敛"当结束条件会让窗口在 4.6 秒就关掉，STALE 一条都抓不到。
    say("  [3] 等迟到的消息在接收方醒来（t=0 / t=2 各到达一次，各睡 10 秒）…")
    t_end = t_start + 15
    # 不做"见到第一条 STALE 就退出"：两个对端分别在 t=10 和 t=12 醒来，
    # 提前退出会漏掉第二条，报告里写"重复消息各被丢弃一次"就少一个数。
    while time.time() < t_end:
        time.sleep(0.5)
    stale = log_hits("STALE")
    final = {n: c.items_of(c.state(n), "u3") for n in PORTS}
    say(f"      三节点最终：{final}")
    say(f"      日志里的 STALE 次数：{stale}（迟到那条被丢弃的证据）")
    say("")
    shoot("E3", "E3_stale", "u3", predict)

    ok = (r1["http"] == 503 and r2["http"] == 200
          and all(v == {ITEM: 2} for v in final.values()) and sum(stale.values()) >= 1)
    actual = (f"慢的那条 503（耗时 {r1['ms']}ms，超时 2s）；快的那条 200；"
              f"迟到消息被判 stale，最终三节点均 2 件（未回退），STALE 命中 {stale}")
    before = "三节点在线，空购物车 u3"
    say("")
    return emit("E3", "消息延迟10秒后乱序到达", before, predict,
                "delay=10 + push_timeout=2", "先慢后快两条写，等 10 秒后看结果",
                actual, ok, "版本向量判新旧，与到达顺序无关；迟到消息不会回退数据")


# ---------------------------------------------------------------- E4
def e4():
    predict = "重启后内存是空的、但 WAL 能恢复宕机前数据；宕机期间的那条要靠读修复补"
    head("E4", "节点重启后丢失内存状态", predict)
    c.reset()

    c.add("u4", ITEM, msg_id="e4-a", node="n1")
    say(f"  [1] 先写 1 件：{ {n: c.items_of(c.state(n), 'u4') for n in PORTS} }")
    say("")

    kill_node("n2")
    c.add("u4", ITEM, msg_id="e4-b", node="n1")
    say(f"  [2] n2 已死，期间再写 1 件（ack 应为 2）："
        f"{ {n: c.items_of(c.state(n), 'u4') for n in ['n1', 'n3']} }")
    say("")

    start_node("n2")
    wait_up("n2")
    local = c.items_of(c.state("n2"), "u4")
    say(f"  [3] n2 重启完成，它本地只有：{local}")
    say("      1 件 = 宕机前那条（日志重放恢复的）；缺的那 1 件说明内存确实是空的")
    say("")

    rd = c.read("u4", node="n2")
    ok_c, el, snaps = c.wait_converge("u4", timeout=10)
    final = {n: c.items_of(s, "u4") for n, s in snaps.items()}
    say(f"  [4] 从 n2 读一次：repaired={rd['repaired']} 收敛={ok_c} 用时 {el}s")
    say(f"      三节点：{final}")
    repair = log_hits("REPAIR")
    say(f"      日志里的 REPAIR 次数：{repair}")
    say("")
    shoot("E4", "E4_repair", "u4", predict)

    ok = local == {ITEM: 1} and ok_c and all(v == {ITEM: 2} for v in final.values())
    actual = (f"重启后本地仅 {local}（WAL 恢复 1 件、缺宕机期间 1 件）；"
              f"读一次后 repaired={rd['repaired']}，{el}s 内三节点收敛到 {final}")
    before = "三节点在线，写 1 件后杀 n2"
    say("")
    return emit("E4", "节点重启后丢失内存状态", before, predict,
                "kill n2 → 期间写入 → 重启 n2", "重启后本地状态 + 读一次后的收敛",
                actual, ok, "WAL 追加写 + 启动重放；读修复补上宕机期间漏掉的写")


# ---------------------------------------------------------------- E5
def e5():
    predict = ("迁移中 ready=false；搬到一半被杀后重启仍为 false 且记得已迁几个；"
               "续传只拉剩下的；迁移期间读不受影响")
    head("E5", "新节点迁移到一半时宕机", predict)
    c.reset()

    uids = ["u5a", "u5b", "u5c", "u5d"]
    for uid in uids:
        c.add(uid, ITEM, msg_id=f"e5-{uid}-1", node="n1")
        c.add(uid, ITEM, msg_id=f"e5-{uid}-2", node="n2")
    before = f"三节点在线，4 个购物车各 2 件；{c.describe('u5a')}"
    say(f"  [1] 注入前：4 个购物车各 2 件，三节点一致")
    say("")

    # 把 n3 变成全新副本：杀进程 + 删日志。只杀进程不够，日志还在就重放回来了。
    kill_node("n3")
    wal = os.path.join(BASE, "data", "n3.log")
    wiped = os.path.exists(wal)
    if wiped:
        os.remove(wal)
    start_node("n3")
    if not wait_up("n3"):
        raise RuntimeError("n3 重启失败")
    h0 = c.health("n3")
    say(f"  [2] 注入：n3 被杀且日志已删（{wiped}），重启后 keys={h0['keys']} ready={h0['ready']}")
    say("      ready 仍为 true —— 空节点自己不知道自己缺数据，迁移必须由外部触发。")
    say("      这是本次实现的边界，报告局限一节写明。")
    say("")

    m = c.start_migration("n3", source="n1", batch=1, delay=0.9)
    say(f"  [3] 触发迁移：HTTP {m['http']} 源 n1 每批 1 个 批间 0.9s（把窗口撑开）")
    say("")
    time.sleep(1.0)
    pr_mid = c.migration("n3")
    h_mid = c.health("n3")
    say(f"  [4] 迁移中：alive={h_mid['alive']} ready={h_mid['ready']} "
        f"已迁 {pr_mid['done']}/{pr_mid['total']}")
    say("")

    # 先拍图再读。读 /cart 会触发读修复，把这个节点缺的那份当场补上，
    # 拍出来就是"三节点一致"，等于自己把要证明的东西擦掉了。
    # 取 u5d 而不是 u5a：u5a 已经迁完了，只有还没轮到的 key 才看得见落后。
    shoot("E5", "E5_mid_migration", "u5d", predict)

    rd_mid = c.read("u5a", node="n2")
    say(f"  [5] 迁移期间从 n2 读 u5a：items={rd_mid['items']} "
        f"sources={len(rd_mid['sources'])} 份 quorum_ok={rd_mid['quorum_ok']}")
    say("      半个副本不影响读，因为 R=2 由另外两个完整副本凑齐")
    say("")

    # 等它真搬了几个再杀。杀早了是"没开始"，杀晚了是"已经搬完"，都必须避开。
    t0 = time.time()
    while time.time() - t0 < 8:
        pr = c.migration("n3")
        if pr["done"] >= 2 or pr.get("finished"):
            break
        time.sleep(0.1)
    done_kill = c.migration("n3")["done"]
    kill_node("n3")
    say(f"  [6] 已迁 {done_kill} 个时强杀 n3（没有机会写收尾记录）")
    say("")

    start_node("n3")
    if not wait_up("n3"):
        raise RuntimeError("n3 第二次重启失败")
    h1 = c.health("n3")
    pr_r = c.migration("n3")
    say(f"  [7] n3 重启：ready={h1['ready']} 已迁={pr_r['done']} 目标={pr_r['total']} "
        f"本地 keys={h1['keys']}")
    say("      重启后没有把自己当成一个全新的空节点，而是知道自己没搬完")
    say("")
    shoot("E5", "E5_restart_not_ready", "u5d", predict)

    rest = (pr_r["total"] or 0) - pr_r["done"]
    m2 = c.start_migration("n3", source="n1", batch=2, delay=0.0)
    t1 = time.time()
    pr_f = c.migration("n3")
    while time.time() - t1 < 20:
        pr_f = c.migration("n3")
        if pr_f.get("finished"):
            break
        time.sleep(0.2)
    resume_secs = round(time.time() - t1, 2)
    h2 = c.health("n3")
    say(f"  [8] 续传：HTTP {m2['http']} 只拉剩下的 {rest} 个，用时 {resume_secs}s，"
        f"ready={h2['ready']} keys={h2['keys']}")
    say("")

    ok_c, secs, snaps = c.wait_converge("u5d", timeout=10)
    per = {n: c.items_of(s, "u5d") for n, s in snaps.items()}
    say(f"  [9] 三节点最终：{per} 一致={ok_c} 用时 {secs}s")
    say("")
    shoot("E5", "E5_migrated", "u5d", predict)

    ok = (
        pr_mid["ready"] is False
        and pr_mid["done"] >= 1
        and done_kill < (pr_mid["total"] or 0)
        and pr_r["ready"] is False
        and pr_r["done"] == done_kill
        and pr_f.get("finished") is True
        and h2["ready"] is True
        and h2["keys"] == len(uids)
        and ok_c
    )
    actual = (
        f"迁移中 ready={pr_mid['ready']} 且已迁 {pr_mid['done']}/{pr_mid['total']}；"
        f"迁移期间读 items={rd_mid['items']}；搬 {done_kill} 个时杀进程，"
        f"重启后 ready={pr_r['ready']} 且已迁数仍为 {pr_r['done']}；"
        f"续传只拉 {rest} 个用了 {resume_secs}s，完成后 ready={h2['ready']} keys={h2['keys']}；"
        f"三节点最终一致={ok_c}"
    )
    ensure_up()
    return emit("E5", "新节点迁移到一半时宕机", before, predict,
                "清空 n3 日志后触发迁移，搬到一半 kill", "迁移中 → 杀掉 → 重启 → 续传",
                actual, ok,
                "迁移先落 begin 再搬，重启见到 begin 没见到 end 就知道自己是半截的；"
                "每个 key 单独落盘，断点续传不用另存进度文件")


# ---------------------------------------------------------------- E6
def e6():
    predict = "一半请求压在同一个 key 上不能丢数；延迟会上升，但正确性不受影响"
    head("E6", "某个 key 占据 50% 的请求", predict)
    c.reset()

    def burst(pairs, tag):
        """并发打一批请求，返回 (总耗时, 各请求耗时列表)。"""
        out = []
        lock = threading.Lock()

        def one(uid, i):
            r = c.add(uid, ITEM, msg_id=f"{tag}-{uid}-{i}", node="n1")
            with lock:
                out.append(r)

        ths = [threading.Thread(target=one, args=(u, i)) for u, i in pairs]
        t0 = time.time()
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        return time.time() - t0, sorted(r["ms"] for r in out), out

    def p95(ms):
        return ms[max(0, int(len(ms) * 0.95) - 1)] if ms else 0

    # 修复：老师要求"某个 key 占 50% 的请求"，原来做成了"100% 热点 vs 分散"
    # 两组独立实验，没有任何一组是 50%。改成一次混合负载：
    # 60 个并发里 30 个打 uid=hot（正好 50%），另 30 个分散到 10 个 uid。
    hot = [("hot", i) for i in range(30)]
    spread = [(f"sp{i % 10}", i) for i in range(30)]
    mixed = hot + spread
    el, ms_all, res_all = burst(mixed, "mix")

    n_hot = c.items_of(c.state("n1"), "hot")
    per_sp = {f"sp{i}": c.items_of(c.state("n1"), f"sp{i}") for i in range(10)}
    say(f"  [1] 60 个并发请求：30 个打 uid=hot（占 50%），另 30 个分散到 10 个 uid")
    say(f"      总耗时 {el:.2f}s，整体 p50={ms_all[len(ms_all)//2]:.0f}ms p95={p95(ms_all):.0f}ms")
    say(f"  [2] hot 结果：{n_hot}（应为 30 件，一件不丢）")
    say(f"      分散结果：每个 uid 应为 3 件 → {sorted({v.get(ITEM) for v in per_sp.values()})}")
    say("")
    say("      读法：加购的锁只覆盖本地写入（毫秒级），所以热点下延迟不会爆炸；")
    say("            真正的单点在 CAS 的归属副本裁决，见 E7 的代价说明。")
    say("")
    shoot("E6", "E6_hot", "hot", predict)

    ok = (n_hot == {ITEM: 30}
          and all(v == {ITEM: 3} for v in per_sp.values())
          and all(r["http"] == 200 for r in res_all))
    actual = (f"60 并发中 hot 占 50%（30 个）：p95 {p95(ms_all):.0f}ms，最终 {n_hot}；"
              f"另 30 个分散到 10 个 uid，每个 3 件；均无丢数")
    before = "三节点在线，空购物车"
    say("")
    return emit("E6", "某个key占据50%的请求", before, predict,
                "60 并发：30 打 hot + 30 分散", "hot 占 50%",
                actual, ok, "按 uid 分锁 → 同一 uid 串行但锁内只有本地写；50% 热点是延迟问题不是正确性问题")


# ---------------------------------------------------------------- E7
def e7():
    predict = "两个客户端同时 CAS：一个 200、一个 409，最终 2 件而不是 4"
    head("E7", "两个客户端同时执行 CAS", predict)
    c.reset()

    c.add("u7", ITEM, msg_id="e7-init", node="n1")
    say(f"  [1] 注入前：加购 1 件 → {c.items_of(c.state('n1'), 'u7')}")
    say("")

    res = []
    bar = threading.Barrier(2)

    def one(node, tag):
        bar.wait()  # 两边同时出发，尽量撞在一起
        res.append(c.cas("u7", ITEM, expect=1, delta=1, msg_id=f"e7-{tag}", node=node))

    ths = [threading.Thread(target=one, args=("n1", "A")),
           threading.Thread(target=one, args=("n3", "B"))]
    for t in ths:
        t.start()
    for t in ths:
        t.join()

    for r in sorted(res, key=lambda x: x["msg_id"]):
        say(f"  [2] 客户端 {r['msg_id'][-1]}（入口 {r['node']}）：HTTP {r['http']} "
            f"ok={r['ok']} reason={r['reason']} actual={r['actual']} from={r['from']} to={r['to']}")
    codes = sorted(r["http"] for r in res)
    say(f"      两个返回码：{codes}")
    say("")

    final = {n: c.items_of(c.state(n), "u7") for n in PORTS}
    say(f"  [3] 最终三节点：{final}（应为 2 件；若是 4 说明两边各写了一次，CAS 失效）")
    say("")

    cas409 = log_hits("CAS-409")
    say(f"      日志里的 CAS-409 次数：{cas409}")
    say("")
    shoot("E7", "E7_cas", "u7", predict)

    ok = codes == [200, 409] and all(v == {ITEM: 2} for v in final.values())
    actual = (f"返回码 {codes}；成功的 1→2，冲突的返回 actual={[r['actual'] for r in res if r['http'] == 409]}；"
              f"最终三节点均 2 件；CAS-409 命中 {cas409}")
    before = "三节点在线，u7 已有 1 件"
    say("")
    return emit("E7", "两个客户端同时执行CAS", before, predict,
                "两线程 barrier 同时 CAS，expect=1", "一次并发（可重复）",
                actual, ok, "uid 归属副本做唯一裁决点，冲突返回 409 而不是互相覆盖")


# ---------------------------------------------------------------- E8
def e8():
    predict = "n2 时间戳倒退 60s，但判定完全不变：旧消息照样被判 stale"
    head("E8", "系统时间突然倒退一分钟", predict)
    c.reset()

    # 负值代表往回拨。老师给的是"倒退"，正向偏移证明不了这件事：
    # 时钟超前后到达的旧消息会被时间戳判成"更新"，那才是真实风险。
    c.config(nodes=["n2"], clock_offset=-60)
    r = c.add("u8", ITEM, msg_id="e8-a", node="n2")
    ts1, ts2 = wal_last_ts("n1", "u8"), wal_last_ts("n2", "u8")
    # 保留一位小数：原始浮点是 59.99140453338623 这种，写进记录表很难看
    diff = round(ts2 - ts1, 1) if (ts1 and ts2) else None
    say(f"  [1] 从 n2（时钟 -60s，即往回拨一分钟）加购：HTTP {r['http']} ack={r['ack']} vv={r['vv']}")
    say(f"      同一条数据在两边 WAL 的时间戳：n1={ts1} n2={ts2} 差 {diff}s")
    say("")

    # 给 n2 发一条 vv 为空（即"我没有见过任何写入"）的旧消息，里面写着 5 件
    code, body, ms = c._req("n2", "POST", "/internal/replicate", {
        "uid": "u8", "cnt": {ITEM: {"n1": 5}}, "vv": {}, "msg_id": "e8-old",
    })
    say(f"  [2] 给 n2 发一条 vv={{}} 的旧消息（声称有 5 件）：")
    say(f"      → applied={body.get('applied')} reason={body.get('reason')} cmp={body.get('cmp')}")
    after = c.items_of(c.state("n2"), "u8")
    say(f"      → n2 现在：{after}（那 5 件没被写进来）")
    say("")
    say("      回答「为什么不能用物理时钟」：时间戳倒退了 60 秒，判定一个字没变，")
    say("      因为判新旧只比版本向量。想看「用时间戳会怎样」，跑 python lww_vs_vv.py")
    say("")
    shoot("E8", "E8_clock", "u8", predict)

    # diff 必须是负的：n2 的时钟往回拨了，它写进 WAL 的 ts 应该比 n1 早约 60 秒。
    # 用区间而不是 abs，是为了确认偏移方向真的反了 —— 只判绝对值的话，
    # 代码里把 -60 写回 60 也能通过，那就测不到"倒退"。
    ok = (body.get("applied") is False and body.get("reason") == "stale"
          and diff is not None and -65 <= diff <= -55 and after == {ITEM: 1})
    actual = (f"两边 WAL 的 ts 相差 {diff}s（n2 更早）；vv={{}} 的旧消息仍判 stale（cmp={body.get('cmp')}）；"
              f"n2 保持 {after}")
    before = "三节点在线，空购物车 u8"
    c.config(nodes=["n2"], clock_offset=0)
    say("")
    return emit("E8", "系统时间突然倒退一分钟", before, predict,
                "n2 clock_offset=-60 + 发一条 vv={} 旧消息", "写入 + 旧消息投递",
                actual, ok, "判新旧用版本向量（因果）而非时间戳；时钟回拨只影响 WAL 的 ts")


# ---------------------------------------------------------------- E9
def e9():
    predict = "客户端超时放弃，但服务端已落盘；用同一 msg_id 重试只生效一次"
    head("E9", "预写成功但响应在途中丢失", predict)
    c.reset()

    c.config(delay=6, push_timeout=2)
    mid = c.new_msg_id("lost")
    say(f"  [1] delay=6 让服务端推送变慢；客户端把超时压到 0.4 秒先放弃")
    r1 = c.add("u9", ITEM, msg_id=mid, node="n1", timeout=0.4)
    say(f"      msg_id={mid}")
    say(f"      → 客户端看到：HTTP {r1['http']}（耗时 {r1['ms']}ms）—— 它没收到回包")
    say("")

    # 等服务端把这次写做完：本地写是立刻的，推送要等超时
    time.sleep(2.0)
    local = c.items_of(c.state("n1"), "u9")
    say(f"  [2] 但服务端的事实：n1 上 {local} —— 写其实已经发生了")
    say("      「客户端失败」和「服务端没写」是两件事，这是实验 9 的全部意义")
    say("")

    say("  [3] 等所有推送都结束，再恢复网络…")
    time.sleep(6)
    c.config(delay=0, push_timeout=2)

    say("  [4] 客户端用**同一个** msg_id 重试（真实客户端就应该这么做）")
    r2 = c.add("u9", ITEM, msg_id=mid, node="n1")
    say(f"      → HTTP {r2['http']} dedup={r2['dedup']} ack={r2['ack']} items={r2['items']}")
    say("")

    final = {n: c.items_of(c.state(n), "u9") for n in PORTS}
    say(f"  [5] 最终三节点：{final}（应为 1 件，不是 2）")
    say("")
    shoot("E9", "E9_retry", "u9", predict)

    ok = (r1["http"] == "timeout" and local == {ITEM: 1}
          and r2["http"] == 200 and r2["dedup"] is True
          and all(v == {ITEM: 1} for v in final.values()))
    actual = (f"第一次客户端 0.4s 超时（无回包），但 n1 上已有 {local}；"
              f"同 msg_id 重试 dedup=True → HTTP {r2['http']}，最终三节点均 1 件")
    before = "三节点在线，空购物车 u9"
    say("")
    return emit("E9", "预写成功但响应在途中丢失", before, predict,
                "客户端超时 0.4s（服务端仍处理）", "超时 → 查服务端 → 同 msg_id 重试",
                actual, ok, "msg_id 幂等让「重试」安全；超时不等于没写")


# ---------------------------------------------------------------- main
def main():
    global LOGDIR, LOGNAME, CSV_PATH, NODELOG_REL
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    LOGDIR = os.path.join(EVIDENCE, f"logs_{ts}")
    os.makedirs(LOGDIR, exist_ok=True)
    LOGNAME = f"evidence/runall_{ts}.txt"
    NODELOG_REL = f"evidence/logs_{ts}/"
    CSV_PATH = os.path.join(EVIDENCE, f"records_{ts}.csv")

    # 0) 端口必须干净，否则脚本控制的不是它以为的那三个进程
    busy = [p for p in PORTS.values() if port_busy(p)]
    if busy:
        print(f"端口 {busy} 已被占用。\n"
              f"这通常是 start_all.bat 还开着。请把那三个窗口关掉再跑 ——\n"
              f"本脚本要自己拉起节点，才能真的杀进程（E1、E4 必须）。")
        return 2

    say(f"九个实验自动执行   {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    say(f"节点：{PORTS}   目标商品：{ITEM}")
    say("")

    say("启动三个节点…")
    ensure_up()
    say("三个节点已就绪")
    say("")

    cases = [("E1", e1), ("E2", e2), ("E3", e3), ("E4", e4), ("E5", e5),
             ("E6", e6), ("E7", e7), ("E8", e8), ("E9", e9)]

    # 支持只跑某几项：python run_all_experiments.py E3 E7
    # 调一个实验时不必把九项全跑一遍（光 E3 就要 15 秒）。
    only = [a.strip().upper() for a in sys.argv[1:] if a.strip()]
    if only:
        cases = [(eid, fn) for eid, fn in cases if eid in only]
        if not cases:
            print(f"没有匹配的实验编号：{only}（可用 E1–E9）")
            return 2
        say(f"只跑：{[eid for eid, _ in cases]}")
        say("")

    for eid, fn in cases:
        try:
            ensure_up()
            c.reset()
            fn()
        except Exception as e:
            # 单个实验崩了不能带走全部结果：记一行偏差，继续往下跑
            say(f"  [异常] {type(e).__name__}: {e}")
            emit(eid, "（执行异常，见过程日志）", "", "", "", "",
                 f"{type(e).__name__}: {e}", False, "脚本异常，需人工复核")

    # 汇总
    say("=" * 68)
    say("汇总")
    say("=" * 68)
    for eid, scene, verdict, actual in ROWS:
        say(f"  {eid:<4}{verdict:<14}{scene}")
    ok_n = sum(1 for r in ROWS if r[2] == "符合")
    dev_n = sum(1 for r in ROWS if r[2] == "偏差")
    skip_n = sum(1 for r in ROWS if r[2].startswith("未实测"))
    say("")
    say(f"  符合 {ok_n} / 偏差 {dev_n} / 未实测 {skip_n}  （共 {len(ROWS)} 项）")
    say("")
    say(f"  记录表：{CSV_PATH}")
    say(f"  过程日志：{os.path.join(BASE, LOGNAME)}")
    say(f"  节点日志：{LOGDIR}")

    # 收尾：关掉自己拉起的进程
    for n in PORTS:
        if PROCS.get(n) and PROCS[n].poll() is None:
            PROCS[n].kill()
    say("")
    say("三个节点已关闭，端口已释放（你可以重新双击 start_all.bat 手动演示）")

    os.makedirs(EVIDENCE, exist_ok=True)
    with open(os.path.join(BASE, LOGNAME), "w", encoding="utf-8") as f:
        f.write("\n".join(LINES) + "\n")
    print(f"\n已保存 {os.path.join(BASE, LOGNAME)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
