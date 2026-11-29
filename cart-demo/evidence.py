"""证据卡生成器：把三个副本的真实状态渲染成一张图，存进 evidence/

为什么要有这个：
  报告和 PPT 需要"某年某月某日某次实验，三个节点的状态长这样"的可追溯证据。
  终端截图有两个问题——窗口关了就没了，而且九次实验的文件名会乱。
  这个脚本每次跑都自动带上时间戳和实验编号，一条命令一张图，不会搞混。

重要：默认只读 /debug/state，绝不调用 /cart/<uid>。
  因为 Step 5 起读操作会顺手做读修复，一旦截图脚本去读，落后的节点
  会被立刻补平，"修复前"的证据就拍不到了。
  要拍"修复后"，显式加 --read=n2，让脚本主动对该节点读一次。

用法：
  python evidence.py S5 "预测：n3 落后，不该被自动追平" u001              # 拍修复前
  python evidence.py S5b "预测：从 n2 读一次后三节点应一致" u001 --read=n2 # 拍修复后

输出：
  evidence/S5_20261129_123045.png
"""

import datetime
import os
import sys

import requests
from PIL import Image, ImageDraw, ImageFont

from faults import DEFAULTS as FAULT_DEFAULTS

BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE, "evidence")
NODES = {"n1": 8001, "n2": 8002, "n3": 8003}
UID = "u001"          # 可以在命令行第三个参数里覆盖

W, H = 1140, 500
BG = "#FFFFFF"
PANEL = "#F7F9FC"
BORDER = "#D6DEE9"
TEXT = "#1F2937"
MUTED = "#6B7280"
GOOD = "#0F6E56"
BAD = "#A32D2D"


def load_font(size, bold=False):
    """中文字体必须显式指定，PIL 默认字体画不出汉字（会变成方块）。"""
    candidates = (
        [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"]
        if bold
        else [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"]
    )
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def mono(size):
    for p in (r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\cour.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return load_font(size)


def fetch(port, path):
    try:
        r = requests.get(f"http://127.0.0.1:{port}{path}", timeout=3)
        return r.json()
    except Exception as e:
        return {"__error__": type(e).__name__}


def fmt_items(items):
    if not items:
        return "（空）"
    return "  ".join(f"{k}={v}" for k, v in sorted(items.items()))


def fmt_map(m, inner=False):
    if not m:
        return "{}"
    if inner:
        return " ".join(f"{k}:{v}" for k, v in sorted(m.items()))
    return "  ".join(f"{k}={{{fmt_map(v, True)}}}" for k, v in sorted(m.items()))


def items_from_cnt(cnt):
    """从"每副本计数器"折算总数量。纯本地计算，不需要发读请求。"""
    return {item: sum(per.values()) for item, per in cnt.items()}


def wrap_entries(text, font, draw, max_w, max_lines=2):
    """按条目（两个空格分隔）装行，防止 cnt 太长溢出卡片。

    商品一多就会超宽，Step 4 时只有 2 个商品没暴露，现在有 4 个就露出来了。
    超出行数时截断并加省略号——证据图要的是"能看清结构"，不是完整清单。
    """
    if not text:
        return [""]
    words = text.split("  ")
    lines, cur = [], ""
    for w in words:
        cand = (cur + "  " + w) if cur else w
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1] + " …"
    return lines


def collect():
    """只拉 /debug/state。节点挂了也照样画，挂掉这件事本身就是证据。

    顺便拉一次 /debug/faults，把"当时开着哪些注入"写进图里。
    没有这一行，报告里就分不清这张图是正常条件下拍的、还是注入故障时拍的 ——
    两种图放在一起对比才说明问题，混在一起就成了"不知道在说什么"。

    再拉一次 /admin/migrate。实验 5 讲的是"活着但没准备好"，
    而 ready 这个字段不在 /debug/state 里，图上看不见就等于没证据。
    """
    data = {}
    for name, port in NODES.items():
        st = fetch(port, "/debug/state")
        fl = {}
        mg = {}
        if "__error__" not in st:
            got = fetch(port, "/debug/faults")
            if "__error__" not in got:
                fl = got.get("faults", {}) or {}
            # 迁移进度单独拉一次。实验 5 的核心证据是 ready 从 false 变 true，
            # 这条状态不在 /debug/state 里，不拉就拍不到。
            prog = fetch(port, "/admin/migrate")
            if "__error__" not in prog:
                mg = prog
        data[name] = {"port": port, "state": st, "faults": fl, "migration": mg}
    return data


def do_read(name):
    """显式触发一次读（会真的修数据），把返回记录下来当作证据。"""
    return fetch(NODES[name], f"/cart/{UID}")


def render(tag, prediction, data, ts, read_node=None, read_res=None):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_title = load_font(26, bold=True)
    f_sub = load_font(15)
    f_h = load_font(17, bold=True)
    f_lbl = load_font(13)
    f_mono = mono(13)
    f_mono_lg = mono(16)
    f_foot = load_font(15)

    d.text((40, 30), f"三副本状态对照 · {tag}", font=f_title, fill=TEXT)
    # 把注入状态写在同一行：正常条件 / delay=6 这种标记必须跟图一起存下来。
    # 必须合并三个节点来看：注入可以只下发给一个节点（实验 8 只给 n2 加
    # clock_offset），只读第一个节点的 faults 会把它显示成"正常条件"，
    # 图就和事实反了。
    active = []
    for info in data.values():
        for k, v in (info.get("faults") or {}).items():
            if v != FAULT_DEFAULTS.get(k) and (k, v) not in active:
                active.append((k, v))
    # 实验 5 没有网络注入，它靠杀进程制造中断。如果这里还写"注入：无"，
    # 看图的人会以为这张图和故障无关。所以迁移未完成时单独标出来。
    mig_busy = any(
        (i.get("migration") or {}).get("active") or (i.get("migration") or {}).get("dirty")
        for i in data.values()
    )
    if active:
        label = "注入中：" + "  ".join(f"{k}={v:g}" for k, v in active[:3])
    elif mig_busy:
        label = "条件：副本迁移未完成（无网络注入，靠杀进程制造）"
    else:
        label = "注入：无（正常条件）"
    d.text(
        (40, 68),
        f"生成时间 {ts}    uid={UID}    N=3 W=2 R=2    {label}",
        font=f_sub,
        fill=(200, 60, 60) if (active or mig_busy) else MUTED,
    )

    d.text((40, 96), "预测", font=f_lbl, fill=MUTED)
    d.text((80, 94), prediction or "（未填写）", font=f_sub, fill=TEXT)
    d.line([(40, 122), (W - 40, 122)], fill=BORDER, width=1)

    # 三个卡片
    cw, ch, gap, top = 340, 240, 20, 140
    snapshots = {}
    for idx, (name, info) in enumerate(data.items()):
        x = 40 + idx * (cw + gap)
        d.rounded_rectangle([x, top, x + cw, top + ch], radius=12, fill=PANEL, outline=BORDER, width=1)

        st = info["state"]
        alive = "__error__" not in st
        d.text((x + 20, top + 18), name, font=f_h, fill=TEXT)
        d.text((x + 20 + 46, top + 22), f":{info['port']}", font=f_mono, fill=MUTED)

        dot = GOOD if alive else BAD
        d.ellipse([x + cw - 34, top + 20, x + cw - 22, top + 32], fill=dot)
        d.text((x + cw - 96, top + 20), "在线" if alive else "不可达", font=f_lbl, fill=dot)

        if not alive:
            d.text((x + 20, top + 90), "节点不可达", font=f_h, fill=BAD)
            d.text((x + 20, top + 118), st.get("__error__", ""), font=f_sub, fill=MUTED)
            snapshots[name] = None
            continue

        # 就绪标记。实验 5 的全部证据就在这四个字上：
        # 进程明明在线，但它承认自己没准备好。
        # 变量名不能叫 tag —— 那是本函数的图片名前缀，覆盖了会写出乱名字的文件。
        mg = info.get("migration") or {}
        if mg:
            if mg.get("active") or mg.get("dirty"):
                badge = f"未就绪 {mg.get('done', 0)}/{mg.get('total') or '?'}"
                bc = BAD
            elif mg.get("ready"):
                badge = "已就绪"
                bc = GOOD
            else:
                badge = "未就绪"
                bc = BAD
            bw = d.textlength(badge, font=f_lbl)
            d.text((x + cw - 20 - bw, top + 34), badge, font=f_lbl, fill=bc)

        cart = st.get("store", {}).get(UID, {})
        vv, cnt = cart.get("vv", {}), cart.get("cnt", {})
        items = items_from_cnt(cnt)
        snapshots[name] = {"items": items, "vv": vv, "cnt": cnt}

        y = top + 52
        d.text((x + 20, y), "items", font=f_lbl, fill=MUTED)
        d.text((x + 20, y + 20),
               wrap_entries(fmt_items(items), f_mono_lg, d, cw - 40, max_lines=1)[0],
               font=f_mono_lg, fill=TEXT)
        y += 54
        d.text((x + 20, y), "vv（版本向量）", font=f_lbl, fill=MUTED)
        d.text((x + 20, y + 20), fmt_map(vv, inner=True) or "{}", font=f_mono, fill=TEXT)
        y += 54
        d.text((x + 20, y), "cnt（每副本计数器）", font=f_lbl, fill=MUTED)
        for i, line in enumerate(wrap_entries(fmt_map(cnt) or "{}", f_mono, d, cw - 40)):
            d.text((x + 20, y + 20 + i * 22), line, font=f_mono, fill=TEXT)

    # 底部判定
    vals = [v for v in snapshots.values() if v is not None]
    d.line([(40, 402), (W - 40, 402)], fill=BORDER, width=1)
    d.text((52, 413), "实际", font=f_lbl, fill=MUTED)

    if len(vals) < 2:
        verdict, color = "可用节点不足两个，无法比较一致性", BAD
    elif all(v == vals[0] for v in vals):
        verdict, color = f"{len(vals)} 个在线节点完全一致（items / vv / cnt 三项都相同）", GOOD
    else:
        diffs = []
        for key in ("items", "vv", "cnt"):
            uniq = {str(v[key]) for v in vals}
            if len(uniq) > 1:
                diffs.append(key)
        verdict, color = f"不一致，差异字段：{'、'.join(diffs)}", BAD

    d.rectangle([40, 413, 44, 433], fill=color)
    d.text((104, 413), verdict, font=f_foot, fill=color)

    # 第二行脚注：优先展示迁移就绪状态（实验 5 专用），
    # 其次是读修复结果，最后给默认的采集方式说明。
    mig = [(n, i.get("migration") or {}) for n, i in data.items()]
    mig = [(n, m) for n, m in mig if m]
    if any(m.get("active") or m.get("dirty") for _, m in mig):
        parts = []
        for n, m in mig:
            if m.get("active") or m.get("dirty"):
                parts.append(
                    f"{n} ready=False（已迁 {m.get('done', 0)}/{m.get('total') or '?'}）"
                )
            else:
                parts.append(f"{n} ready=True")
        line = "就绪状态：" + "    ".join(parts)
    elif read_res is not None and "__error__" not in read_res:
        line = (
            f"从 {read_node} 读一次 → sources={read_res.get('sources')}  "
            f"repaired={read_res.get('repaired')}  quorum_ok={read_res.get('quorum_ok')}"
        )
    elif len(vals) < 3:
        line = "提示：不可达节点恢复后，任一副本被读一次即可自动追平（读修复，Step 5）。"
    else:
        line = "采集方式：只读 /debug/state，不触发读修复。"
    d.text((104, 442), line, font=f_sub, fill=MUTED)

    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"{tag}_{ts}.png")
    img.save(path)
    return path, verdict


def main():
    global UID
    args = [a for a in sys.argv[1:]]
    read_node = None
    rest = []
    for a in args:
        if a.startswith("--read"):
            read_node = a.split("=", 1)[1] if "=" in a else "n1"
        else:
            rest.append(a)

    tag = rest[0] if len(rest) > 0 else "snapshot"
    prediction = rest[1] if len(rest) > 1 else ""
    if len(rest) > 2:
        UID = rest[2]
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    read_res = do_read(read_node) if read_node else None
    data = collect()
    path, verdict = render(tag, prediction, data, ts, read_node, read_res)
    print(f"已保存 {path}")
    print(f"判定：{verdict}")
    if read_res is not None:
        print(f"读 {read_node} 的结果：{read_res}")


if __name__ == "__main__":
    main()
