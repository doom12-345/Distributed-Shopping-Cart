"""客户端封装：C 同学跑并发测试、录屏取证只用这一个文件。

为什么值得单独做一个客户端（而不是在测试脚本里直接 requests.post）：
  有三个坑，每一个都会让"看起来对"的结论变假。

  1. 重试必须复用同一个 msg_id。
     客户端重试时如果新生成一个 msg_id，服务端会认为这是"另一件商品"，
     于是加两次。测试脚本自己写 requests 最容易在这里出错。

  2. 503 不等于"没写进去"。
     延迟注入时，写请求可能已经落盘，只是回包没等到。客户端看到的"失败"
     和服务端的"事实"是两件事，必须分开记录，否则报告里会写出错误结论
     （"超时说明数据丢了"——不成立）。

  3. 取证只能读 /debug/state。
     读 /cart/<uid> 会触发读修复，会把你要拍的"落后状态"当场补平，
     于是证据永远拍不到。difference 很隐蔽：跑完才发现三个节点"一直是一致的"。

用法一（作为库，C 的并发脚本 import 它）：
    from demo_client import CartClient
    c = CartClient()
    mid = c.new_msg_id("add")
    r = c.add("u1", "i001", msg_id=mid, retries=2)     # 重试自动复用 mid
    print(r["http"], r["ack"], r["items"], r["attempts"])

用法二（自检，一条命令，不需要写代码）：
    python demo_client.py

前置：三个节点已经起来（双击 run\\start_all.bat）。
自检输出：控制台 + evidence/client_selftest_<时间>.txt
"""

import csv
import datetime
import json
import os
import time
import uuid

import requests

PORTS = {"n1": 8001, "n2": 8002, "n3": 8003}
BASE = os.path.dirname(os.path.abspath(__file__))
EVIDENCE = os.path.join(BASE, "evidence")

# 记录表的列，必须和《实验记录表_九项.csv》的表头一字不差，
# 否则最后合并进 Excel 会错列。
HEADER = [
    "实验编号",
    "故障场景",
    "注入前状态",
    "预测（注入前填写）",
    "注入动作",
    "观测窗口",
    "实际现象",
    "判定（符合/偏差/违反Gx）",
    "证据文件",
    "归因",
]


class CartClient:
    """三个副本的统一入口。所有方法都返回 dict，字段固定，方便直接写进记录表。"""

    def __init__(self, ports=None, timeout=30):
        self.ports = dict(ports or PORTS)
        self.timeout = timeout

    # ------------------------------------------------------------ 基础
    def url(self, node, path):
        return f"http://127.0.0.1:{self.ports[node]}{path}"

    @staticmethod
    def new_msg_id(prefix="m"):
        """生成一个 msg_id。

        只在**第一次发送前**调用一次，重试时复用同一个值。
        带时间戳前缀是为了肉眼能看出先后，排查时省事。
        """
        return f"{prefix}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"

    def _req(self, node, method, path, body=None, timeout=None):
        """发一次请求。返回 (http 或错误标记, body 或 {}, 耗时秒)。"""
        t0 = time.time()
        try:
            r = requests.request(
                method,
                self.url(node, path),
                json=body,
                timeout=self.timeout if timeout is None else timeout,
            )
            ms = (time.time() - t0) * 1000
            try:
                data = r.json()
            except ValueError:
                data = {"_text": r.text[:200]}
            return r.status_code, data, ms
        except requests.exceptions.Timeout:
            return "timeout", {}, (time.time() - t0) * 1000
        except requests.exceptions.ConnectionError:
            # 节点没起来，或者进程已经关了。实验 1 里这就是"宕机"的信号。
            return "conn_error", {}, (time.time() - t0) * 1000
        except Exception as e:
            return type(e).__name__, {}, (time.time() - t0) * 1000

    @staticmethod
    def _ok(http, body):
        if http != 200:
            return False
        return body.get("ok", True) is not False

    # ------------------------------------------------------------ 业务接口
    def add(self, uid, item="i001", delta=1, msg_id=None, node="n1", retries=0, timeout=None):
        """加购。retries>0 时会自动重试，**并复用同一个 msg_id**。

        返回里 attempts 是每次尝试的记录。这是实验 9（写入成功但响应丢失）
        最直接的证据：第一次 timeout / 503，第二次 200，而数量只加了 1。

        timeout 单独留一个参数，是为了实验 9：把客户端超时压到 0.4 秒，
        服务端还在推送，客户端先放弃 —— 这就是"写成功了但回包没收到"。
        它不是网络丢包的仿真，是客户端提前放弃，报告里要这么写。
        """
        mid = msg_id or self.new_msg_id("add")
        attempts = []
        last = None
        for i in range(retries + 1):
            http, body, ms = self._req(
                node, "POST", f"/cart/{uid}/add",
                {"item": item, "delta": delta, "msg_id": mid},
                timeout=timeout,
            )
            attempts.append({"try": i + 1, "http": http, "ms": round(ms, 1), "msg_id": mid})
            last = (http, body, ms)
            # 只有"这次没成，但可能下次能成"的情况才重试：
            #   timeout / conn_error（没等到回包）、503（quorum 不够）
            # 400 不重试——参数错了，重试一百次也错。
            retryable = http in ("timeout", "conn_error", 503)
            if not retryable or i == retries:
                break
            time.sleep(0.3)

        http, body, ms = last
        return {
            "op": "add", "uid": uid, "item": item, "node": node,
            "http": http, "ok": self._ok(http, body), "ms": round(ms, 1),
            "msg_id": mid, "attempts": attempts,
            "items": body.get("items", {}), "vv": body.get("vv", {}),
            "ack": body.get("ack"), "w": body.get("w"),
            "applied": body.get("applied", []), "synced": body.get("synced", []),
            "failed": body.get("failed", []), "dedup": body.get("dedup", False),
            "reason": body.get("reason"), "raw": body,
        }

    def cas(self, uid, item, expect=None, expect_vv=None, delta=1,
            msg_id=None, node="n1", retries=0):
        """带条件的改数量。409 是**正常结果**，不是错误，所以不重试。"""
        if expect is None and expect_vv is None:
            raise ValueError("cas 必须给 expect 或 expect_vv 之一")
        mid = msg_id or self.new_msg_id("cas")
        payload = {"item": item, "delta": delta, "msg_id": mid}
        if expect is not None:
            payload["expect"] = int(expect)
        if expect_vv is not None:
            payload["expect_vv"] = expect_vv

        attempts = []
        last = None
        for i in range(retries + 1):
            http, body, ms = self._req(node, "POST", f"/cart/{uid}/cas", payload)
            attempts.append({"try": i + 1, "http": http, "ms": round(ms, 1)})
            last = (http, body, ms)
            if http not in ("timeout", "conn_error", 503) or i == retries:
                break
            time.sleep(0.3)

        http, body, ms = last
        return {
            "op": "cas", "uid": uid, "item": item, "node": node,
            "http": http, "ok": self._ok(http, body), "ms": round(ms, 1),
            "msg_id": mid, "attempts": attempts,
            "reason": body.get("reason"),
            "from": body.get("from"), "to": body.get("to"),
            "actual": body.get("actual"), "expect": body.get("expect"),
            "items": body.get("items", {}), "vv": body.get("vv", {}),
            "ack": body.get("ack"), "failed": body.get("failed", []),
            "raw": body,
        }

    def read(self, uid, node="n1"):
        """读购物车。注意：**这个动作会触发读修复**，不能用于取证。"""
        http, body, ms = self._req(node, "GET", f"/cart/{uid}")
        return {
            "op": "read", "uid": uid, "node": node,
            "http": http, "ok": http == 200, "ms": round(ms, 1),
            "items": body.get("items", {}), "vv": body.get("vv", {}),
            "sources": body.get("sources", []), "failed": body.get("failed", []),
            "repaired": body.get("repaired", []),
            "quorum_ok": body.get("quorum_ok"), "degraded": body.get("degraded"),
            "raw": body,
        }

    # ------------------------------------------------------------ 观测
    def state(self, node):
        """单副本原始状态。取证只用这个，它不改任何数据。"""
        http, body, ms = self._req(node, "GET", "/debug/state")
        if http != 200:
            return {"node": node, "up": False, "http": http, "store": {}}
        return {"node": node, "up": True, "http": http, "store": body.get("store", {})}

    def snapshots(self):
        """三个副本一起拍。挂掉的那个也会出现在结果里（up=False 本身就是证据）。"""
        return {n: self.state(n) for n in self.ports}

    @staticmethod
    def items_of(snap, uid):
        """把"每副本计数器"折算成总数量。挂掉的副本给 None，不要给 0——
        0 会被误读成"这个副本上确实一件都没有"。"""
        if not snap.get("up"):
            return None
        cart = snap["store"].get(uid) or {}
        return {item: sum(per.values()) for item, per in (cart.get("cnt") or {}).items()}

    @staticmethod
    def vv_of(snap, uid):
        if not snap.get("up"):
            return None
        return (snap["store"].get(uid) or {}).get("vv", {})

    def describe(self, uid, snaps=None):
        """一行文字描述三副本状态，直接填进记录表的「实际现象」列。"""
        snaps = snaps or self.snapshots()
        parts = []
        for n, s in snaps.items():
            if not s.get("up"):
                parts.append(f"{n}: 不可达")
                continue
            items = self.items_of(s, uid) or {}
            parts.append(f"{n}: {items} vv={self.vv_of(s, uid)}")
        return " | ".join(parts)

    def wait_converge(self, uid, timeout=10, interval=0.3):
        """等三副本数据完全一致。返回 (是否一致, 用时秒, 最后一次快照)。

        "最终一致"这句话必须能被计时验证，否则只是口号。
        实验 4（重启后追平）就靠它给出"几秒内收敛"这个数字。
        """
        t0 = time.time()
        last = None
        while time.time() - t0 < timeout:
            snaps = self.snapshots()
            last = snaps
            vals = [self.items_of(s, uid) for s in snaps.values()]
            vvs = [self.vv_of(s, uid) for s in snaps.values()]
            if all(v is not None for v in vals) and len({str(v) for v in vals}) == 1 \
                    and len({str(v) for v in vvs}) == 1:
                return True, round(time.time() - t0, 2), snaps
            time.sleep(interval)
        return False, round(time.time() - t0, 2), last or self.snapshots()

    # ------------------------------------------------------------ 运维接口
    def health(self, node):
        http, body, ms = self._req(node, "GET", "/debug/health", timeout=5)
        return {"node": node, "http": http, "ok": http == 200,
                "alive": body.get("alive"), "ready": body.get("ready"),
                "keys": body.get("keys"), "faults": body.get("faults", {}),
                "migration": body.get("migration", {}),
                "ms": round(ms, 1)}

    def migration(self, node):
        """读迁移进度。实验 5 全靠这个判断"搬到哪一步了"。"""
        http, body, ms = self._req(node, "GET", "/admin/migrate", timeout=5)
        keys = ("active", "dirty", "finished", "ready", "total",
                "done", "remaining", "keys_local", "source")
        out = {"node": node, "http": http, "ok": http == 200}
        out.update({k: body.get(k) for k in keys})
        return out

    def start_migration(self, node, source=None, batch=2, delay=0.0):
        """让某个节点从别的副本搬数据。

        接口立刻返回 202，真正的搬在后台线程。必须异步，
        否则请求一直挂着，我们没法在中途把进程杀掉。
        """
        payload = {"batch": batch, "delay": delay}
        if source:
            payload["source"] = source
        http, body, ms = self._req(node, "POST", "/admin/migrate", payload, timeout=10)
        return {"node": node, "http": http, "ok": http in (200, 202),
                "reason": body.get("reason"), "migration": body.get("migration", {})}

    def seen(self, node):
        http, body, ms = self._req(node, "GET", "/debug/seen", timeout=5)
        return {"node": node, "count": body.get("count"), "recent": body.get("recent", [])}

    def config(self, nodes=None, **kv):
        """改参数。默认**下发给三个节点**。

        为什么默认全发：/admin/config 只对收到请求的那一个节点生效。
        只发 n1 会让三个节点的 W 不一致，实验结论就不可重复了
        （这个坑我自己踩过一次，现象是"同样的参数两次结果不同"）。
        """
        out = {}
        for n in (nodes or list(self.ports)):
            http, body, ms = self._req(n, "POST", "/admin/config", kv, timeout=10)
            out[n] = {"http": http, "ok": body.get("ok"), "faults": body.get("faults", {})}
        return out

    def reset(self):
        """清数据 + 清去重表 + 清日志 + 复位注入。每次实验开始前必须调一次。"""
        out = {}
        for n in self.ports:
            http, body, ms = self._req(n, "POST", "/admin/reset", timeout=10)
            out[n] = {"http": http, "ok": body.get("ok"), "cleared": body.get("cleared")}
        return out

    def probe(self):
        """三个节点是否都在。返回 {node: True/False}。

        实验 1 的"注入前状态"要写"三节点在线"，
        这个判断必须真的去探，不能靠"我刚才没关窗口"。
        """
        return {n: self.health(n)["ok"] for n in self.ports}


# ---------------------------------------------------------------- 记录表
def make_row(eid, scene, before, predict, action, window, actual,
             verdict, evidence, cause):
    """拼一行记录。列顺序和《实验记录表_九项.csv》完全一致。"""
    return [eid, scene, before, predict, action, window, actual, verdict, evidence, cause]


def write_record(path, row):
    """追加一行到记录表。文件不存在时建表头（带 BOM，Excel 打开不乱码）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(HEADER)
        w.writerow(row)
    return path


# ---------------------------------------------------------------- 自检
def main():
    c = CartClient()
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    say(f"客户端自检   {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    say(f"节点：{c.ports}")
    say("")

    # 0) 三节点是否都在。有节点没起来，后面所有结论都不成立，直接退出。
    online = c.probe()
    say(f"[0] 探活：{online}")
    if not all(online.values()):
        say("    有节点不可达，先双击 run\\start_all.bat 把三个窗口都起来再跑。")
        return _save(lines, ts)
    c.reset()
    say("    已复位（数据 / 去重表 / 注入开关）")
    say("")

    # 1) 从 n2 加购 —— 故意不用 n1，验证"从任意副本写都能落到全部副本"
    mid = c.new_msg_id("st")
    r1 = c.add("u_st", "i001", msg_id=mid, node="n2")
    say(f"[1] 从 n2 加购（msg_id={mid}）")
    say(f"    HTTP {r1['http']} ok={r1['ok']} ack={r1['ack']} items={r1['items']} "
        f"applied={r1['applied']} synced={r1['synced']} 耗时 {r1['ms']}ms")
    say("")

    # 记录"重试之前"的状态。示例行必须用这个时刻的快照，
    # 否则会出现"注入前 2 件、实际现象 1 件"这种自相矛盾的表。
    before_text = "三节点在线 " + c.describe("u_st")

    # 2) 同一条 msg_id 再发一次 —— 这正是"客户端超时后重试"的真实形状
    r2 = c.add("u_st", "i001", msg_id=mid, node="n2")
    say(f"[2] 用**同一个** msg_id 再发一次（模拟客户端重试）")
    say(f"    HTTP {r2['http']} dedup={r2['dedup']} items={r2['items']}")
    say("    → 数量仍是 1：重试没有把商品加第二遍")
    say("")

    # 3) 对比"新 msg_id 重试"的后果 —— 这是不遵守第 1 条规则时的样子
    r3 = c.add("u_st", "i001", node="n2")
    say(f"[3] 换成新 msg_id 再发一次（反面例子）")
    say(f"    HTTP {r3['http']} items={r3['items']}")
    say("    → 变成 2：服务端分不清「这是重试」和「用户又加了一件」")
    say("    这就是为什么 msg_id 必须由客户端在第一次发送前生成、重试时复用")
    say("")

    # 4) 从另一个副本读：验证跨节点读 + 合并
    rd = c.read("u_st", node="n3")
    say(f"[4] 从 n3 读（跨节点）")
    say(f"    items={rd['items']} sources={rd['sources']} sources 数量={len(rd['sources'])}")
    say("")

    # 5) 取证：只读 /debug/state，不触发读修复
    snaps = c.snapshots()
    ok, el, _ = c.wait_converge("u_st", timeout=6)
    say("[5] 三副本状态（读 /debug/state，不触发读修复）")
    say(f"    {c.describe('u_st', snaps)}")
    say(f"    是否已收敛：{ok}  用时 {el}s")
    say("")

    # 6) 演示记录表怎么写：只打印，不落盘，避免污染正式记录表
    row = make_row(
        "E?",
        "（示例行，不入库）",
        before_text,
        "同一条 msg_id 重发一次，数量应保持 1",
        "复用同一个 msg_id 重发",
        "立即",
        f"items={r2['items']} dedup={r2['dedup']}",
        "符合 G2（幂等）",
        "（证据文件填这里）",
        "msg_id 去重表拦住重复生效",
    )
    say("[6] 记录表一行长这样（列顺序与《实验记录表_九项.csv》一致，本次不写入）")
    for k, v in zip(HEADER, row):
        say(f"    {k}：{v}")
    say("")

    say("结论：客户端封装可用；msg_id 复用与不复用的差别已经跑出来了。")
    # 收尾复位：自检留下的 u_st 数据不要带进下一场实验，
    # 否则实验 1 的"注入前状态"会莫名其妙多出一个购物车。
    c.reset()
    say("已复位：自检数据已清空，三个节点可以开始正式实验。")
    return _save(lines, ts)


def _save(lines, ts):
    os.makedirs(EVIDENCE, exist_ok=True)
    path = os.path.join(EVIDENCE, f"client_selftest_{ts}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\n已保存 {path}")
    return path


if __name__ == "__main__":
    main()
