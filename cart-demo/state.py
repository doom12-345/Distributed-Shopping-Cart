"""共享运行时状态：配置、内存存储、锁、写入日志（WAL）。

为什么单独一个文件：
  Step 6 结束时 node.py 已经有 533 行，老师一句"翻到那一刻"要滚很久。
  拆分后的职责是：
    state.py        全局状态（本文件）：我是谁、数据放哪、锁怎么分
    api_cart.py     用户接口：加购 / CAS / 读
    api_internal.py 副本之间的接口：收推送 / 供拉取
    api_admin.py    运维接口：健康、状态、配置、清库
    node.py         只负责把上面几块拼起来并启动

为什么这些状态不能跟着蓝图走：
  Flask 的蓝图里不能放"模块级全局变量"给别的蓝图用（每个蓝图各自 import 会拿到
  不同的副本），而副本之间、接口之间必须共享同一份 STORE 和同一把锁。
  所以统一放这里，谁要谁 import 这一份。
"""

import json
import os
import threading
import time

import dedupe
import faults
from model import from_legacy_items

# ---------------------------------------------------------------- 配置区
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE_DIR, "data"))

NODE_ID = os.environ.get("NODE_ID", "n1")
PORT = int(os.environ.get("PORT", "8001"))

# 监听地址。本地跑默认只听回环，别的机器连不进来。
# 放进容器时必须设成 0.0.0.0，否则容器之间互相访问不到，
# 表现为"自己读写都正常，一推送就超时"。
HOST = os.environ.get("HOST", "127.0.0.1")

# 副本总数 / 写需要几个确认 / 读需要凑几份。运行时可用 /admin/config 改。
CONFIG = {"n": 3, "w": 2, "r": 2}

# 实验 4 用：启动时不加载日志，模拟"内存状态丢了"。默认关闭。
WIPE_ON_START = os.environ.get("WIPE_ON_START", "0") == "1"

# ---------------------------------------------------------------- 迁移状态区
# 实验 5（新节点迁移到一半时宕机）的状态机。三个字段各管一件事：
#   active   内存态，后台线程是否正在搬（进程活着才有意义）
#   dirty    磁盘态，日志里有 begin 却没有 end —— 也就是"我是半截的"
#   done     已搬完的 uid 集合，重启后靠它实现断点续传，不用另存进度文件
# 已知局限：ready 只反映"迁移有没有搬完"，不反映"手里有没有数据"。
# 一个从没被要求迁移的空节点仍然会说 ready=true。这条写进报告的局限一节，
# 没有假装解决。
MIGRATION = {
    "active": False,
    "dirty": False,
    "finished": False,
    "source": None,
    "total": 0,
    "done": set(),
    # reset 时递增；后台迁移线程发现 token 变了就自己退出，
    # 避免把数据写回刚被清空的 WAL（详见 migrate._run）。
    "generation": 0,
}

# ---------------------------------------------------------------- 存储区
STORE = {}                              # uid -> {"cnt": ..., "vv": ...}
WAL_PATH = os.path.join(DATA_DIR, f"{NODE_ID}.log")

# ---------------------------------------------------------------- 锁
# 按 uid 分锁：同一个购物车串行，不同购物车互不影响。
# 实验 7（单 key 热点）的结论——瓶颈在"单 uid 串行"——就来自这一层。
_locks_guard = threading.Lock()
_locks = {}
_wal_lock = threading.Lock()


def uid_lock(uid):
    with _locks_guard:
        if uid not in _locks:
            _locks[uid] = threading.Lock()
        return _locks[uid]


# ---------------------------------------------------------------- 工具函数
def log(tag, msg):
    print(f"[{NODE_ID}] {time.strftime('%H:%M:%S')} {tag:<8} {msg}", flush=True)


def now():
    """当前时间戳（秒），已叠加 clock_offset —— 也就是"这个节点以为自己现在几点"。

    关键一点：全项目没有任何一处用这个值判断数据新旧，判新旧只靠版本向量。
    它唯一的用途是写进日志、以及做 LWW 与版本向量的对比演示
    （lww_vs_vv.py）。所以把时钟拨快一分钟，系统的判定结果一个字都不变。
    """
    return time.time() + faults.clock_offset()


def wal_append(rec):
    """追加一条记录并强制刷盘（fsync）。

    write() 只是交给操作系统，断电就没了；fsync() 才是真落盘。
    我们敢说"返回成功 = 已落盘"，靠的是这一行。
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    with _wal_lock:
        with open(WAL_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())


def load_wal():
    """启动时重放日志恢复内存状态。

    记的是"写完之后的状态"而不是"做了什么动作"，
    所以重放多少遍结果都一样，不会出现"重启后数量翻倍"的事故。
    """
    if WIPE_ON_START:
        log("WAL", "WIPE_ON_START=1，故意不加载日志（模拟丢内存）")
        return 0
    if not os.path.exists(WAL_PATH):
        return 0

    n = 0
    with open(WAL_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            op = rec.get("op")

            # 迁移的三条记录先单独处理。它们里的 begin 与 end 没有 uid，
            # 直接走下面的通用分支会 KeyError。
            # 状态机的意义就在这三行：重启后见到 begin 没见到 end，
            # 就等于大声告诉你"我上次没搬完"，而不是安静地当个空节点。
            if op == "migrate_begin":
                MIGRATION["dirty"] = True
                MIGRATION["finished"] = False
                MIGRATION["source"] = rec.get("source")
                MIGRATION["done"] = set()
                n += 1
                continue
            if op == "migrate_plan":
                MIGRATION["total"] = int(rec.get("total") or 0)
                n += 1
                continue
            if op == "migrate_end":
                MIGRATION["dirty"] = False
                MIGRATION["finished"] = True
                n += 1
                continue
            if op == "migrate":
                MIGRATION["dirty"] = True
                MIGRATION["done"].add(rec.get("uid"))
                # 不 continue：这个 key 的数据也要恢复进 STORE

            uid = rec["uid"]
            if "cnt" in rec:
                STORE[uid] = {"cnt": rec["cnt"], "vv": rec["vv"]}
            else:
                # Step 3 的旧格式，兼容一下，免得升级后必须清库
                STORE[uid] = {"cnt": from_legacy_items(rec["items"]), "vv": rec["vv"]}
            # 顺手把去重表也重建起来 —— 重启后客户端再重试一次也不会重复加
            if not dedupe.should_skip(rec.get("msg_id")):
                dedupe.remember(rec["msg_id"], uid)
            n += 1
    log("WAL", f"重放 {n} 条记录，恢复 {len(STORE)} 个购物车，去重表 {dedupe.size()} 条")
    if MIGRATION["dirty"]:
        log(
            "MIGRATE",
            f"检测到未完成的迁移：已迁 {len(MIGRATION['done'])} 个"
            f"，目标 {MIGRATION['total'] or '未知'} 个，ready 保持 false 直到续传完成",
        )
    return n
