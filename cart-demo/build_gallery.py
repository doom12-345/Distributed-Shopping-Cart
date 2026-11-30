# -*- coding: utf-8 -*-
"""把九项实验的证据图装订成一个单文件 HTML 图册。

用法（在 cart-demo 目录下）：python build_gallery.py
输出：../证据图册_九项实验.html

图片以 base64 内嵌，单文件可直接发送或存档，不依赖相对路径。
浏览器打开后可打印为 PDF，每张卡片独立分页。
"""

import base64
import datetime
import os

HERE = os.path.dirname(os.path.abspath(__file__))
EV = os.path.join(HERE, "evidence")
OUT = os.path.join(os.path.dirname(HERE), "证据图册_九项实验.html")
RUNLOG = "runall_20261130_100018.txt"

# lines 是该实验在 runall 日志中的行段，证据引用要与记录表一致
CARDS = [
    {
        "eid": "E1",
        "title": "一个副本突然宕机",
        "verdict": "符合",
        "cls": "ok",
        "cond": "终止 n3 进程，不是暂停",
        "imgs": ["E1_n3_killed_20261130_100026.png"],
        "lines": "11-28",
        "note": "n3 停止后写入一次并读取一次。写入返回 200，确认数为 2，恰好满足 W=2。读取凑齐 2 份来源，校验通过，购物车为 2 件。",
        "read": "W=2 的本意就是允许一个副本不可用而不阻塞写入，代价是余量归零，再来一次故障就没有退路。",
        "data": [("写入返回", "200"), ("确认数", "2"), ("读取来源", "2 份")],
    },
    {
        "eid": "E2",
        "title": "网络双向分区期间",
        "verdict": "符合",
        "cls": "ok",
        "cond": "三节点同时丢弃全部消息，重复发送设为 3 次",
        "imgs": ["E2_partition_20261130_100032.png"],
        "lines": "31-50",
        "note": "分区期间写入返回 503，确认数为 1，n2 与 n3 均为空。这一步的作用是证明链路真的断了，而不是推送失败但数据已经到达对端。",
        "read": "确认数不足阈值时拒绝提交，是系统在主动拒绝一次不安全的成功。",
        "data": [("写入返回", "503"), ("确认数", "1"), ("n2 与 n3", "空")],
    },
    {
        "eid": "E2",
        "title": "分区恢复后与重复发送",
        "verdict": "符合",
        "cls": "ok",
        "cond": "撤销丢弃，读取一次，随后同一 msg_id 连发 3 次",
        "imgs": ["E2_recovered_20261130_100032.png"],
        "lines": "31-50",
        "note": "从 n2 读一次后触发读修复，n1 的数据被补齐到 n2 与 n3。同一 msg_id 连发 3 次，去重表挡下多余写入，最终三节点都是 2 件而不是 4 件。",
        "read": "读修复让落后的副本在读取路径上被动追平，去重表让重试变得安全，这两件事共同支撑了分区恢复后的收敛。",
        "data": [("修复对象", "n2 与 n3"), ("三节点最终", "均 2 件"), ("重复发送", "3 次只生效 1 次")],
    },
    {
        "eid": "E3",
        "title": "消息延迟 10 秒后乱序到达",
        "verdict": "符合",
        "cls": "ok",
        "cond": "接收侧延迟 10 秒，推送超时 2 秒",
        "imgs": ["E3_stale_20261130_100047.png"],
        "lines": "53-68",
        "note": "慢消息等待 4056 毫秒后返回 503。后发的快消息先到，先发的迟到消息到达后被版本向量判为过期并丢弃，n2 与 n3 各记录一次。最终三节点都是 2 件。",
        "read": "判定新旧只比较版本向量，与到达顺序无关。所以迟到不等于覆盖，乱序不会让已经写入的数据回退。",
        "data": [("慢消息耗时", "4056 毫秒"), ("过期判定", "n2 一次 n3 一次"), ("三节点最终", "均 2 件")],
    },
    {
        "eid": "E4",
        "title": "节点重启后丢失内存状态",
        "verdict": "符合",
        "cls": "ok",
        "cond": "终止 n2，期间写入一件，随后重启 n2",
        "imgs": ["E4_repair_20261130_100052.png"],
        "lines": "71-90",
        "note": "重启后 n2 本地只有 1 件，来自 WAL 重放。宕机期间写入的那件不在本机，读一次后触发读修复，n2 在 0.01 秒内追平，三节点收敛到 2 件。",
        "read": "内存丢失不等于数据丢失，前提是写路径先落盘再返回。WAL 负责恢复宕机前的内容，读修复负责补上宕机期间漏掉的内容。",
        "data": [("重放恢复", "1 件"), ("修复对象", "n2"), ("收敛耗时", "0.01 秒")],
    },
    {
        "eid": "E5",
        "title": "迁移进行中：新副本未就绪",
        "verdict": "符合",
        "cls": "ok",
        "cond": "清空 n3 日志后重启，触发从 n1 分批拉取，每批 1 个 key，批间停 0.9 秒",
        "imgs": ["E5_mid_migration_20261130_100055.png"],
        "lines": "93-126",
        "note": "n3 卡片右上角是红色的未就绪 2/4，items 为空；n1 与 n2 已就绪且各 2 件。搬迁期间从 n2 读一次，仍为 2 件，来源 3 份，校验通过。",
        "read": "半个副本不影响读，因为读要凑两份，另外两个完整副本足够。就绪与存活分成两个字段，才能表达在线但没准备好这件事。",
        "data": [("已迁", "2/4"), ("n3 就绪", "假"), ("搬迁期间读", "2 件")],
    },
    {
        "eid": "E5",
        "title": "搬到一半被杀，重启后仍知道自己没搬完",
        "verdict": "符合",
        "cls": "ok",
        "cond": "已迁 2 个时强制终止 n3，随后重启",
        "imgs": ["E5_restart_not_ready_20261130_100057.png"],
        "lines": "93-126",
        "note": "重启后 n3 就绪仍为假，已迁数量仍为 2，本地 keys 为 2。重放日志时见到开始记录而未见到结束记录，据此判定自己是半截的。",
        "read": "如果只在内存里标记正在迁移，重启后无法区分全新的空节点与半截节点，就绪门槛会失效。开始记录先落盘，是这一项能够成立的前提。",
        "data": [("重启后就绪", "假"), ("已迁数量", "仍为 2"), ("本地 keys", "2")],
    },
    {
        "eid": "E5",
        "title": "续传完成后三节点一致",
        "verdict": "符合",
        "cls": "ok",
        "cond": "再次触发迁移，只拉剩余 2 个",
        "imgs": ["E5_migrated_20261130_100057.png"],
        "lines": "93-126",
        "note": "续传耗时 0.21 秒，完成后就绪恢复为真，本地 4 个购物车，三节点全部已就绪且完全一致，收敛 0.01 秒。",
        "read": "断点不依赖额外的进度文件，由日志重放得出已迁集合。少一个状态文件，就少一处可能与日志不一致的地方。",
        "data": [("续传耗时", "0.21 秒"), ("完成后 keys", "4"), ("收敛", "0.01 秒")],
    },
    {
        "eid": "E6",
        "title": "单个 key 承受 50% 的请求",
        "verdict": "符合",
        "cls": "ok",
        "cond": "60 并发里 30 个打同一购物车（占 50%），另 30 个分散到 10 个购物车",
        "imgs": ["E6_hot_20261130_100058.png"],
        "lines": "129-144",
        "note": "总耗时 0.51 秒，整体 p95 为 463 毫秒。热点购物车最终 30 件，分散的 10 个各 3 件，60 个请求全部返回 200。",
        "read": "加购的锁只覆盖本地写入，毫秒级释放，所以一半请求压在同一个 key 上也不丢数。本组没有纯分散对照，延迟上升不能全部归给热点。真正的单点在 CAS 的归属裁决，见 E7。",
        "data": [("热点结果", "30 件"), ("整体 p95", "463 毫秒"), ("并发数", "60")],
    },
    {
        "eid": "E7",
        "title": "两个客户端同时执行 CAS",
        "verdict": "符合",
        "cls": "ok",
        "cond": "两线程栅栏同步后同时提交，期望值均为 1",
        "imgs": ["E7_cas_20261130_100058.png"],
        "lines": "147-165",
        "note": "返回码一个 200 一个 409。成功的那次把数量从 1 改为 2，冲突的那次读到实际值为 2 后放弃。n3 记录一次 409。最终三节点都是 2 件，不是 4 件。",
        "read": "同一个购物车由归属副本做唯一裁决点，冲突方收到 409 而不是互相覆盖。这是把并发写变成串行判定，代价是归属副本成为单点。",
        "data": [("返回码", "200 与 409"), ("三节点最终", "均 2 件"), ("冲突记录", "1 次")],
    },
    {
        "eid": "E8",
        "title": "系统时间突然倒退一分钟",
        "verdict": "符合",
        "cls": "ok",
        "cond": "把 n2 时钟往回拨 60 秒，再投递一条空版本向量的旧消息",
        "imgs": ["E8_clock_20261130_100058.png"],
        "lines": "168-185",
        "note": "图顶红色标记为注入中，偏移值为负 60。n2 与 n1 的 WAL 时间戳相差 60.0 秒且 n2 更早，旧消息仍被判为过期，比较结果稳定。n2 保持 1 件。",
        "read": "判定新旧只看版本向量，物理时钟只写进日志，不参与裁决。时钟往回拨也不影响正确性。若改用最后写入获胜，这条消息时间更晚，会直接覆盖正确数据。",
        "data": [("时钟偏移", "负 60.0 秒"), ("旧消息判定", "过期"), ("n2 结果", "1 件不变")],
    },
    {
        "eid": "E9",
        "title": "写入成功但响应在途中丢失",
        "verdict": "符合",
        "cls": "ok",
        "cond": "客户端超时设为 0.4 秒，服务端照常处理",
        "imgs": ["E9_retry_20261130_100107.png"],
        "lines": "188-208",
        "note": "客户端在 407 毫秒时放弃并报超时，此时 n1 上已有 1 件。用同一 msg_id 重试，去重命中返回 200，最终三节点都是 1 件。",
        "read": "超时是客户端视角的失败，不等于服务端没有写入。带幂等标识的重试是安全的，可以放心重发。",
        "data": [("客户端超时", "407 毫秒"), ("n1 已写入", "1 件"), ("重试后", "仍 1 件")],
    },
]


def b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def build():
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    parts = []
    parts.append("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>九项实验证据图册</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 32px 20px 64px;
    background: #f2f3f5; color: #1f2328;
    font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
    line-height: 1.7; -webkit-font-smoothing: antialiased;
  }
  .wrap { max-width: 960px; margin: 0 auto; }
  header { margin-bottom: 28px; }
  h1 { font-size: 26px; font-weight: 650; margin: 0 0 10px; letter-spacing: .5px; }
  .sub { font-size: 13px; color: #6b7280; margin: 0 0 4px; }
  .howto {
    background: #fff; border: 1px solid #e6e8eb; border-radius: 10px;
    padding: 16px 20px; margin: 18px 0 26px; font-size: 13.5px; color: #3d444d;
  }
  .howto b { color: #1f2328; }
  .howto ol { margin: 8px 0 0; padding-left: 20px; }
  .howto li { margin: 3px 0; }
  .toc { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 26px; }
  .toc a {
    font-size: 12.5px; color: #3d444d; text-decoration: none;
    background: #fff; border: 1px solid #e6e8eb; border-radius: 999px;
    padding: 4px 12px;
  }
  .toc a:hover { border-color: #c9ced6; color: #0b0d10; }
  .card {
    background: #fff; border: 1px solid #e6e8eb; border-radius: 12px;
    padding: 22px 26px 24px; margin-bottom: 20px;
  }
  .head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
  .eid {
    font-size: 12px; font-weight: 700; letter-spacing: .6px;
    color: #4b5563; background: #eef0f3; border-radius: 5px; padding: 2px 8px;
  }
  h2 { font-size: 18px; font-weight: 620; margin: 0; letter-spacing: .3px; }
  .tag {
    font-size: 12px; font-weight: 600; border-radius: 999px; padding: 2px 10px;
    margin-left: auto;
  }
  .tag.ok { color: #12833f; background: #e8f6ed; border: 1px solid #c9e8d5; }
  .tag.skip { color: #6b7280; background: #f1f2f4; border: 1px solid #e2e4e8; }
  .cond { font-size: 13px; color: #6b7280; margin: 0 0 14px; }
  .cond b { color: #3d444d; font-weight: 600; }
  figure { margin: 0 0 14px; }
  figure img {
    width: 100%; display: block; border: 1px solid #e6e8eb; border-radius: 8px;
  }
  figure img.zoom { cursor: zoom-in; }
  figcaption { font-size: 12px; color: #8a919a; margin-top: 8px; }
  .note { font-size: 14px; margin: 0 0 12px; color: #24292f; }
  .read { font-size: 13.5px; color: #4b5563; margin: 0 0 14px;
          border-left: 2px solid #e6e8eb; padding-left: 12px; }
  .data { display: flex; flex-wrap: wrap; gap: 10px; margin: 0 0 14px; }
  .kv {
    border: 1px solid #eceef1; border-radius: 8px; padding: 7px 14px;
    background: #fafbfc;
  }
  .kv i { font-style: normal; display: block; font-size: 11.5px; color: #8a919a; line-height: 1.4; }
  .kv b { font-weight: 650; font-size: 14px; color: #1f2328; }
  .ref { font-size: 12px; color: #8a919a; margin: 0; }
  .ref code { font-family: Consolas, "Courier New", monospace; color: #4b5563; }
  footer { text-align: center; font-size: 12px; color: #9aa1aa; margin-top: 34px; }
  #lb {
    display: none; position: fixed; inset: 0; z-index: 99;
    background: rgba(12, 14, 18, .88); padding: 28px 20px;
    overflow: auto; cursor: zoom-out;
    align-items: flex-start; justify-content: center;
  }
  #lb img { background: #fff; border-radius: 6px; max-width: none; height: auto; }
  #lb .hint { position: fixed; right: 24px; bottom: 20px; color: #cfd4da; font-size: 12px; }
  @media print {
    body { background: #fff; padding: 0; }
    .wrap { max-width: none; }
    .toc, .howto, #lb { display: none; }
    .card { border: none; padding: 0 0 18px; margin: 0 0 6px; page-break-inside: avoid; }
    .card + .card { page-break-before: always; }
    figure img { border: 1px solid #ddd; }
    footer { display: none; }
  }
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>九项实验证据图册</h1>
  <p class="sub">购物车场景三副本 KV 存储　实验编号 E1 至 E9　实物记录见 evidence 目录</p>
  <p class="sub">生成时间 """ + now + """　　数据来源 """ + RUNLOG + """ 与 records_20261130_100018.csv</p>
</header>
<div class="howto">
  <b>怎么看这几张图</b>
  <ol>
    <li>每张图顶部是标题与采集方式，副标题标出当时的注入条件，红色文字表示注入正在进行。</li>
    <li>中间三个卡片是 n1 n2 n3 各自的内存状态，依次是商品明细，版本向量，每副本计数器。</li>
    <li>底部是图内自动生成的判定，与记录表的结论一一对应，不需要另行核对。</li>
    <li>取证只读调试状态接口，不经过购物车读取路径，因此不会触发读修复而改变被观测的现场。</li>
  </ol>
</div>
<div class="toc">""")

    for idx, c in enumerate(CARDS):
        label = c["eid"] + " " + c["title"]
        parts.append('  <a href="#%s-c%d">%s</a>\n' % (c["eid"].lower(), idx, label))

    parts.append("</div>\n")

    for idx, c in enumerate(CARDS):
        anchor = "%s-c%d" % (c["eid"].lower(), idx)
        parts.append('<section class="card" id="%s">\n' % anchor)
        parts.append('  <div class="head"><span class="eid">%s</span><h2>%s</h2>'
                     '<span class="tag %s">%s</span></div>\n'
                     % (c["eid"], c["title"], c["cls"], c["verdict"]))
        parts.append('  <p class="cond"><b>注入条件</b>　%s</p>\n' % c["cond"])

        if c["imgs"]:
            for k, name in enumerate(c["imgs"]):
                src = os.path.join(EV, name)
                if not os.path.exists(src):
                    raise SystemExit("缺少图片：" + src)
                cap = "图 %d-%d　%s　点击图片可放大" % (idx + 1, k + 1, name)
                parts.append('  <figure><img class="zoom" src="data:image/png;base64,%s" '
                             'alt="%s" onclick="zoom(this)">'
                             '<figcaption>%s</figcaption></figure>\n' % (b64(src), name, cap))
        else:
            parts.append('  <p class="note" style="color:#8a919a;border:1px dashed #dcdfe4;'
                         'border-radius:8px;padding:34px 16px;text-align:center;">'
                         '本项未实测，无证据图</p>\n')

        parts.append('  <p class="note">%s</p>\n' % c["note"])
        parts.append('  <p class="read">%s</p>\n' % c["read"])
        parts.append('  <div class="data">')
        for k, v in c["data"]:
            parts.append('<span class="kv"><i>%s</i><b>%s</b></span>' % (k, v))
        parts.append("</div>\n")
        parts.append('  <p class="ref">证据　<code>evidence/%s 第 %s 行</code></p>\n'
                     % (RUNLOG, c["lines"]))
        parts.append("</section>\n")

    parts.append("""<footer>
  图片由 evidence.py 生成　数据由 run_all_experiments.py 采集　单文件内嵌不依赖外部图片
</footer>
</div>
<div id="lb" onclick="this.style.display='none'">
  <img id="lbi" alt="">
  <span class="hint">点击任意位置关闭</span>
</div>
<script>
function zoom(el) {
  document.getElementById('lbi').src = el.src;
  document.getElementById('lb').style.display = 'flex';
}
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') { document.getElementById('lb').style.display = 'none'; }
});
</script>
</body>
</html>
""")

    html = "".join(parts)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    print("OK", OUT)
    print("SIZE %.1f KB" % (os.path.getsize(OUT) / 1024.0))
    print("CARDS", len(CARDS))
    print("IMAGES", sum(len(c["imgs"]) for c in CARDS))


if __name__ == "__main__":
    build()
