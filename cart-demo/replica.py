"""副本通信：推写、拉读、单点补数据。

为什么单独一个文件：
  node.py 已经有三百行，而"复制"是最容易被老师追问的一块
  （超时多少、失败了算不算、失败了之后谁来补），单独放方便现场翻。

超时为什么做成可调：
  默认 2 秒。实验 3 会人为注入 10 秒延迟，那时必须调到 15 秒左右，
  否则所有复制都会被判成失败——那不是系统坏了，是我们自己没等够。
  调法是 POST /admin/config {"push_timeout": 15}，不用重启进程。
"""

import hashlib
import os

import requests

import faults

# 节点名只在 state.py 里读一次，这里引用那一份，避免"两个 NODE_ID"
# 以后一个改了另一个没改，节点会互相认不出自己（这种 bug 极难查）。
from state import NODE_ID

# 三个副本的地址。用环境变量覆盖，方便以后换成 Docker 里的主机名。
_DEFAULT = "n1=127.0.0.1:8001,n2=127.0.0.1:8002,n3=127.0.0.1:8003"
PEERS = os.environ.get("PEERS", _DEFAULT)

# 一次复制最多等多久（秒）。运行时可改，见 set_timeout。
_timeout = float(os.environ.get("PUSH_TIMEOUT", "2"))


def get_timeout():
    return _timeout


def set_timeout(seconds):
    """改超时。实验 3 注入 10 秒延迟前，必须先把这里调大。"""
    global _timeout
    _timeout = float(seconds)
    return _timeout


def parse_peers(text):
    """把 "n1=127.0.0.1:8001,n2=..." 解析成 {n1: (host, port)}。"""
    out = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        name, addr = part.split("=")
        host, port = addr.rsplit(":", 1)
        out[name.strip()] = (host.strip(), int(port))
    return out


ALL_NODES = parse_peers(PEERS)


def others():
    """除自己以外的副本。"""
    return {n: a for n, a in ALL_NODES.items() if n != NODE_ID}


def _call(method, url, payload, timeout):
    """发一次内部请求，路上先过一遍故障开关。

    返回 (状态码或错误标记, 响应体或 None)：
      ("dropped", None)   被 drop 参数丢掉，根本没发出去
      ("timeout", None)   发了但没等到回包
      (200, {...})        正常
      (500 / "ConnectionError", None)  其他失败

    这里只做"发送侧"的两种故障（丢包、重复发）。
    延迟和卡死故意放在接收侧（api_internal._inbound_delay），原因见 faults.py：
    发送侧 sleep 再发，timeout 不计入那段 sleep，永远等不到超时，演示就假了。
    """
    if faults.should_drop():
        return "dropped", None

    last = (None, None)
    # dup > 1 时同一条消息连发多次。接收方的 msg_id 去重表负责挡住重复生效，
    # 所以这里可以放心重复发 —— 这正是实验 2 要演示的东西。
    #
    # 修复：任一次 200 就算成功，后一次的超时/失败不能覆盖已经拿到的确认。
    # 接收端幂等，所以"第一次已写入、第二次超时"时数据确实到了对方；
    # 若把最终结果记成 timeout，quorum 会少算一个 ack，W=2 明明够了却返回 503。
    # 注意必须跑满次数、不能一成功就 break：实验 2 要靠三次到达来验证 DEDUP 命中。
    ok_result = None
    last = (None, None)
    for _ in range(faults.dup_times()):
        try:
            r = requests.request(method, url, json=payload, timeout=timeout)
            body = None
            if r.status_code == 200:
                try:
                    body = r.json()
                except ValueError:
                    body = {}
                ok_result = (200, body)  # 记住成功，但继续重发以产生 DEDUP 证据
            else:
                last = (r.status_code, body)
        except requests.exceptions.Timeout:
            if last[0] is None:
                last = ("timeout", None)
        except Exception as e:
            if last[0] is None:
                last = (type(e).__name__, None)
    return ok_result if ok_result is not None else last


def push_to(name, uid, cnt, vv, msg_id, timeout=None):
    """把一份写推给指定副本。返回 True/False。

    读修复时用：发现某个副本落后了，就单独给它补一份。
    """
    host, port = ALL_NODES[name]
    payload = {"uid": uid, "cnt": cnt, "vv": vv, "msg_id": msg_id}
    code, _ = _call(
        "POST",
        f"http://{host}:{port}/internal/replicate",
        payload,
        timeout if timeout is not None else _timeout,
    )
    return code == 200


def push_write(uid, cnt, vv, msg_id, timeout=None):
    """把一次写推给所有其他副本，同步等待结果。

    返回 (acked, failed)：
      acked  = [{"node": "n2", "applied": True}, ...]   对方回了 200
      failed = [{"node": "n3", "error": "timeout"}, ...] 对方没回应

    为什么同步等而不是后台异步：
      W=2 的 quorum 要求"等到够数才返回成功"。
      如果先返回再慢慢推，"写入成功"就成了谎话。

    为什么这里是串行推（一个副本推完再推下一个）：
      代码简单、顺序可预测，演示时日志一眼能对上。
      代价是注入 10 秒延迟时，三个副本要等 20 秒以上（两个对端）。
      真实系统会并发推，报告的"可优化点"里写这一条。
    """
    timeout = _timeout if timeout is None else timeout
    payload = {"uid": uid, "cnt": cnt, "vv": vv, "msg_id": msg_id}

    acked, failed = [], []
    for name, (host, port) in others().items():
        url = f"http://{host}:{port}/internal/replicate"
        code, body = _call("POST", url, payload, timeout)
        if code == 200:
            # applied=False 表示对方"比我还新"，没写入但数据不旧于本次。
            # 这种情况仍然算确认（见 quorum.write_quorum 的说明）。
            applied = True if body is None else body.get("applied", True)
            acked.append({"node": name, "applied": applied})
        elif code == "dropped":
            failed.append({"node": name, "error": "dropped"})
        elif code == "timeout":
            failed.append({"node": name, "error": "timeout"})
        else:
            failed.append({"node": name, "error": f"HTTP {code}" if isinstance(code, int) else code})
    return acked, failed


def fetch_from(name, uid, timeout=None):
    """从指定副本拉一份原始状态 {cnt, vv}。拉不到返回 None。

    读操作和读修复都靠它。注意这里读的是内部的原始结构，
    不是折算后的总数量——修复需要每个副本的计数器，光有总数没法合并。
    """
    host, port = ALL_NODES[name]
    code, body = _call(
        "GET",
        f"http://{host}:{port}/internal/cart/{uid}",
        None,
        timeout if timeout is not None else _timeout,
    )
    return body if code == 200 else None


def fetch_keys(name, timeout=None):
    """从指定副本拉取它手里的全部 uid 列表。迁移用。

    为什么不复用 /debug/state：
      那是运维/取证接口，将来可能被关掉或者加鉴权；
      迁移是业务动作，应该有自己稳定的内部接口。
    返回 None 表示没拉到，空列表表示对方确实一个 key 也没有，
    这两种情况对迁移的含义完全不同，不能混成一个返回值。
    """
    host, port = ALL_NODES[name]
    code, body = _call(
        "GET",
        f"http://{host}:{port}/internal/keys",
        None,
        timeout if timeout is not None else _timeout,
    )
    if code != 200 or body is None:
        return None
    return body.get("uids") or []


def owner_of(uid):
    """这个 uid 的归属副本 —— CAS 的串行化点。

    为什么 CAS 必须有一个归属节点：
      两个客户端同时改同一个购物车，如果各自在自己节点上判断再写，
      两边都会看到"当前是 2"，都加成功，最后变成 4（Step 4 已经证明合并会保留两边）。
      想要一个成功一个失败，就必须有一个唯一的地方做"比较 + 写入"。

    为什么用 md5 而不是内置 hash()：
      Python 的 hash() 每个进程都带随机盐，三个进程算出来的结果不一样，
      会把同一个 uid 判给不同节点 —— 这个 bug 极难查。
    """
    names = sorted(ALL_NODES)
    h = int(hashlib.md5(uid.encode("utf-8")).hexdigest(), 16)
    return names[h % len(names)]


def forward_cas(uid, payload, timeout=None):
    """把 CAS 请求转给归属副本，返回 (状态码, 响应体)。

    归属副本自己收到时不会再转（它检查 owner == 自己），所以不会循环。
    """
    name = owner_of(uid)
    host, port = ALL_NODES[name]
    try:
        r = requests.post(
            f"http://{host}:{port}/cart/{uid}/cas",
            json=payload,
            headers={"X-CAS-Forward": NODE_ID},
            timeout=timeout if timeout is not None else max(_timeout * 3, 5),
        )
        return r.status_code, r.json()
    except requests.exceptions.Timeout:
        return 504, {"ok": False, "reason": "owner_timeout", "owner": name}
    except Exception as e:
        return 502, {"ok": False, "reason": "owner_unreachable", "owner": name, "error": type(e).__name__}

