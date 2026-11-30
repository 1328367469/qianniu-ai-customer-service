"""
locator.py —— 跨分辨率 / 跨客户机的 UI 动态定位核心。

【要解决的交付问题】
把机器人交付给不同客户时，对方电脑分辨率、缩放比例、千牛窗口大小都不同。
写死像素坐标（如 600,800）在客户机上必然对不上。本模块的解法分三层：

  1) 启动把接待中心"最大化"(SW_MAXIMIZE) —— 消除窗口位置/大小的随机性；
  2) 每台客户机首次运行用视觉模型对当前窗口做一次"标定"，把各元素坐标
     存成 layout.json（按 0~1 归一化，与分辨率/DPI 无关）；
  3) 之后所有点击/截图坐标 = 当前窗口左上角 + 归一化比例 × 当前窗口宽高；
  4) 视觉不可用时，回退到开发机标定好的默认比例 DEFAULT_FRAC，仍可用；
  5) 运行中若检测到窗口尺寸变化，自动重新标定。

这样客户机无论是 1366×768 还是 4K 屏、缩放 100% 还是 150%，都能自动对齐。
"""
import os
import json
import time
import qn_config
from paths import LAYOUT_PATH
from vision_client import VisionClient, parse_json_text

# 开发机(窗口 1638×1000)标定得到的比例坐标，作为无视觉时的回退值。
# 格式：点=[cx,cy]，区域=[x1,y1,x2,y2]，全部 0~1 归一化。
DEFAULT_FRAC = {
    "input_box":    [0.366, 0.800],
    "send_btn":     [0.592, 0.974],
    "list_region":  [0.037, 0.130, 0.256, 0.700],
    "chat_region":  [0.244, 0.100, 0.635, 0.720],
    "input_region": [0.275, 0.735, 0.635, 0.935],
}


def load_layout():
    """读已存标定；没有返回 None（调用方会回退默认比例）。"""
    if os.path.exists(LAYOUT_PATH):
        try:
            with open(LAYOUT_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return None


def save_layout(frac):
    with open(LAYOUT_PATH, "w", encoding="utf-8") as f:
        json.dump(frac, f, ensure_ascii=False, indent=2)


def calibrate_via_vision(img_path, api_key):
    """用视觉模型返回归一化(0~1)坐标。失败返回 None（交由默认比例兜底）。"""
    if not api_key:
        return None
    vc = VisionClient("qwen-vl", api_key, "qwen-vl-plus")
    prompt = ("这是千牛客服接待中心窗口截图。请识别下列 UI 元素，用归一化坐标(0~1, "
              "以图片左上角为原点,x向右y向下)返回，只输出JSON："
              '{"input_box":[cx,cy],"send_btn":[cx,cy],'
              '"list_region":[x1,y1,x2,y2],"chat_region":[x1,y1,x2,y2],'
              '"input_region":[x1,y1,x2,y2]}')
    try:
        raw = vc.analyze(img_path, prompt)
        d = parse_json_text(raw)
        # 严格格式校验：input_box/send_btn 必须是 [cx,cy] 两点；region 必须是四值框；
        # 且全部在 0~1。视觉模型常把"点"误给成"框"，这种直接判无效回退。
        need2 = ("input_box", "send_btn")
        need4 = ("list_region", "chat_region", "input_region")
        for k in need2:
            v = d.get(k)
            if not v or len(v) != 2 or not all(0.0 <= float(x) <= 1.0 for x in v):
                raise ValueError(f"{k} 格式错误(需2值点)")
        for k in need4:
            v = d.get(k)
            if not v or len(v) != 4 or not all(0.0 <= float(x) <= 1.0 for x in v):
                raise ValueError(f"{k} 格式错误(需4值框)")
        return d
    except Exception as e:
        print("视觉标定失败/格式无效，回退默认比例:", e)
        return None


def coords_for_rect(rect, frac=None):
    """把归一化比例映射成【窗口相对】坐标（原点=窗口左上角，与分辨率/DPI 无关）。

    返回的坐标统一用于两类操作：
      - 对 ImageGrab.grab(window_rect) 得到的整窗截图直接 crop；
      - 配合 click(win_left + x, win_top + y) 做屏幕点击。
    这样客户机无论分辨率/缩放如何，都只需"当前窗口几何 + 比例"推导，零写死像素。
    """
    frac = frac or load_layout() or DEFAULT_FRAC
    l, t, r, b = rect
    W, H = r - l, b - t
    if W <= 0 or H <= 0:
        # 最小化/窗口重绘瞬间不能安全推导点击或裁剪坐标。
        return {}

    def pt(p):
        return (int(p[0] * W), int(p[1] * H))

    def reg(p):
        return (int(p[0] * W), int(p[1] * H),
                int(p[2] * W), int(p[3] * H))

    return {
        "input_box": pt(frac["input_box"]),
        "send_btn": pt(frac["send_btn"]),
        "list_region": reg(frac["list_region"]),
        "chat_region": reg(frac["chat_region"]),
        "input_region": reg(frac["input_region"]),
    }


def find_send_button(win_img, win_rect):
    """多策略定位"发送"按钮，返回其质心的【窗口相对】坐标。

    win_img 应为 ImageGrab.grab(window_rect) 得到的整窗截图（原点=窗口左上角）；
    win_rect 仅用于取窗口宽高 (W,H)。返回的坐标同为窗口相对，可直接存入 COORDS。

    发送按钮是输入行右下角的实心彩色按钮，为兼容不同主题做两级定位：
      1) 蓝色按钮（千牛默认主题，最精确、抗干扰）；
      2) 通用高饱和彩色按钮（蓝/绿/橙/红等主题均可，兜底更健壮）。
    为什么不用纯比例坐标：千牛输入行是"贴窗口右下角固定边距"布局，纯比例
    缩放对边缘锚定元素会失准（实测最大化后偏差可达 115px）。
    本地像素检测零成本、跨分辨率、确定性；找不到返回 None（调用方回退比例坐标）。
    """
    try:
        l, t, r, b = win_rect
        W, H = r - l, b - t
        iw, ih = win_img.size
        if W <= 0 or H <= 0 or iw <= 0 or ih <= 0:
            return None
        # 最大化后右侧是「智能」侧栏，旧实现取最右彩色像素会误命中它或输入法
        # 浮窗。发送按钮位于聊天列最下方，且不会进入窗口最右 20%。
        sx1, sx2 = int(iw * 0.45), int(iw * 0.80)
        sy1, sy2 = int(ih * 0.84), ih - 4
        sx1, sx2 = max(0, sx1), min(iw, sx2)
        sy1, sy2 = max(0, sy1), min(ih, sy2)
        if sx2 <= sx1 or sy2 <= sy1:
            return None
        region = win_img.crop((sx1, sy1, sx2, sy2)).convert("RGB")
        px = region.load()
        w, h = region.size

        def find_components(mode):
            points = set()
            for yy in range(0, h, 2):
                for xx in range(0, w, 2):
                    rr, gg, bb = px[xx, yy]
                    mx, mn = max(rr, gg, bb), min(rr, gg, bb)
                    blue = bb > 160 and bb - rr > 60 and bb - gg > 40 and rr < 140
                    colored = mx > 150 and mx - mn > 50
                    if (mode == "blue" and blue) or (mode == "colored" and colored):
                        points.add((xx, yy))
            out = []
            while points:
                seed = points.pop()
                todo, comp = [seed], [seed]
                while todo:
                    x, y = todo.pop()
                    for nx in (x - 2, x, x + 2):
                        for ny in (y - 2, y, y + 2):
                            if (nx, ny) in points:
                                points.remove((nx, ny))
                                todo.append((nx, ny))
                                comp.append((nx, ny))
                xs, ys = [p[0] for p in comp], [p[1] for p in comp]
                x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
                bw, bh = x2 - x1 + 2, y2 - y1 + 2
                density = len(comp) * 4.0 / float(max(1, bw * bh))
                # 发送按钮是扁平实心矩形；不满足形状一律不用。
                if 38 <= bw <= 180 and 18 <= bh <= 70 and density >= 0.28:
                    out.append((x1, y1, x2, y2))
            return out

        candidates = find_components("blue") or find_components("colored")
        if not candidates:
            return None
        # 优先最靠下的按钮；同一行才选最右者。
        x1, y1, x2, y2 = max(candidates, key=lambda c: (((c[1] + c[3]) / 2), c[2]))
        return (int((x1 + x2) / 2) + sx1, int((y1 + y2) / 2) + sy1)
    except Exception:
        return None


def button_pixel_score(win_img, xy, radius=16):
    """统计按钮中心周围【饱和彩色像素】占比，用于区分「发送(蓝底)」与「关闭(白底)」。

    千牛底部两个按钮外形极像：发送=蓝底白字，关闭=白底灰字。只靠位置和比例
    都无法稳定区分（比例坐标失准时坐标正好落在关闭上，就会触发关闭会话弹窗）。
    用「彩色占比」做最后一道硬校验：发送按钮区域彩色占比通常 >50%；
    关闭按钮几乎为 0。
    """
    try:
        rgb = win_img.convert("RGB")
        px = rgb.load()
        iw, ih = rgb.size
        cx, cy = int(xy[0]), int(xy[1])
        x1, x2 = max(0, cx - radius), min(iw - 1, cx + radius)
        y1, y2 = max(0, cy - radius), min(ih - 1, cy + radius)
        if x2 <= x1 or y2 <= y1:
            return 0.0
        tot = col = 0
        for yy in range(y1, y2, 2):
            for xx in range(x1, x2, 2):
                rr, gg, bb = px[xx, yy]
                mx, mn = max(rr, gg, bb), min(rr, gg, bb)
                tot += 1
                if mx > 120 and mx - mn > 40:   # 饱和彩色
                    col += 1
        return col / float(tot) if tot else 0.0
    except Exception:
        return 0.0


def verify_send_button(win_img, xy, min_ratio=0.30):
    """点击前硬校验：该点确实像「彩色发送按钮」才允许点。

    这是防止误点「关闭会话」的最后闸门——比例坐标失准、视觉误判、页面重绘
    都可能让坐标落到关闭按钮上，而关闭会触发千牛二次确认弹窗、打断人工接待。
    校验不通过一律不点，宁可漏发一条也不能误关会话。
    """
    return button_pixel_score(win_img, xy) >= min_ratio


def detect_modal_dialog(win_img, win_rect, min_band_w=380, min_band_h=18):
    """检测窗口是否弹出了【居中的模态确认框】（千牛「未回复/草稿未发送，确认仍要关闭会话吗」）。

    为什么必须检测它：弹窗一旦弹出就遮罩聊天窗口、抢走焦点，之后所有粘贴、
    点击全部失效（2026-09-24 13:34 实测：两个候选输入点粘贴后均无变化）；
    更糟的是它与聊天区中部重叠，会让「聊天区有变化=已发送」误判成发送成功。

    真实取证（1638x1200 事故截图）：弹窗是一块 x705~1216、y445~640+ 的纯白面板，
    其头部是一条 511px 宽、约 45px 高的蓝色实心横条；而聊天区底色是 (240,242,245)，
    普通聊天气泡不会出现这么宽的饱和色横条。
    判据：在窗口中央带（y 25%~65%）内，找「连续 ≥min_band_h 高、每行 ≥min_band_w 宽」
    的饱和色横条。底部(0.96H)的发送按钮、顶部(0~0.1H)的页签都不在中央带内，不误触发。
    返回 (x1,y1,x2,y2,fill行数) 或 None。
    """
    try:
        rgb = win_img.convert("RGB")
        px = rgb.load()
        iw, ih = rgb.size
        y1, y2 = int(ih * 0.25), int(ih * 0.65)
        x1, x2 = int(iw * 0.20), int(iw * 0.90)
        step = 2
        rows = []          # (y, 该行饱和像素的 min/max x, 个数)
        for yy in range(y1, y2, step):
            cnt = 0
            mn_x = mx_x = -1
            for xx in range(x1, x2, step):
                rr, gg, bb = px[xx, yy]
                mx, mn = max(rr, gg, bb), min(rr, gg, bb)
                if mx > 120 and mx - mn > 40:
                    cnt += 1
                    if mn_x < 0:
                        mn_x = xx
                    mx_x = xx
            if cnt * step >= min_band_w:
                rows.append((yy, mn_x, mx_x, cnt * step))
        if not rows:
            return None
        # 找连续行段（允许 1 个采样步的间隙）
        best = [rows[0]]
        cur = [rows[0]]
        for r in rows[1:]:
            if r[0] - cur[-1][0] <= step * 2:
                cur.append(r)
            else:
                if len(cur) > len(best):
                    best = cur
                cur = [r]
        if len(cur) > len(best):
            best = cur
        band_h = (best[-1][0] - best[0][0] + step) 
        if band_h < min_band_h:
            return None
        bx1 = min(r[1] for r in best)
        bx2 = max(r[2] for r in best)
        return (bx1, best[0][0], bx2, best[-1][0], len(best))
    except Exception:
        return None


def locate_send_via_vision(img_path, api_key):
    """视觉兜底：像素法找不到发送按钮时，直接问视觉模型「发送按钮在哪」。

    返回归一化 (cx, cy) 或 None。仅在像素法失败时调用（极低频，不烧额度）。
    """
    if not api_key:
        return None
    try:
        vc = VisionClient("qwen-vl", api_key, "qwen-vl-plus")
        prompt = ("这是千牛客服聊天窗口截图。底部一行的右下角有一个蓝色(或橙/绿等彩色)"
                  "实心「发送」按钮，它左边紧挨着一个白底灰字的「关闭」按钮。"
                  "请只返回「发送」按钮中心点的归一化坐标(0~1，以图左上角为原点)，"
                  "只输出JSON：{\"send_btn\":[cx,cy]}。若图中没有发送按钮，输出 {}")
        d = parse_json_text(vc.analyze(img_path, prompt))
        v = (d or {}).get("send_btn")
        if v and len(v) == 2 and all(0.0 <= float(x) <= 1.0 for x in v):
            return (float(v[0]), float(v[1]))
    except Exception as e:
        print("视觉定位发送按钮失败:", e)
    return None


def derive_input_box(send_xy, win_rect):
    """由发送按钮位置推导输入框取点（输入框是大面积区域，容差高）。

    send_xy 为窗口相对坐标，返回的也是窗口相对坐标。
    开发机实测：input 相对 send 偏移约 (-0.22*W, -170px)。
    输入框很宽，横向按窗口宽度比例回退；纵向输入行高度固定，用固定像素。
    """
    sx, sy = send_xy
    l, t, r, b = win_rect
    W = r - l
    return (int(sx - 0.22 * W), int(sy - 170))


def find_input_box(win_img, win_rect, send_xy):
    """在发送按钮左侧、底部区域用像素法找【大面积白色文本输入区】。

    为什么需要：derive_input_box 的固定偏移（-170px）在不同窗口高度下会
    偏到工具栏或聊天区（2026-09-24 实测粘贴两次都落空）。千牛输入区是
    底部一块近乎纯白的区域，直接检测白块更可靠。

    算法：在 y ∈ [send_y-300, send_y+10]、x ∈ [send_x-0.55W, send_x-90]
    范围内，逐行统计近白像素（RGB≥242）占比，取最靠下的一段连续白色行带
    （输入区贴底，聊天区在其上方，中间隔着灰色工具栏行），行带中线上的
    白色像素中位数即输入点。失败返回 None。
    """
    try:
        l, t, r, b = win_rect
        W, H = r - l, b - t
        sx, sy = send_xy
        px = win_img.convert("RGB").load()
        iw, ih = win_img.size
        x1 = max(0, min(int(sx - 0.55 * W), iw - 1))
        x2 = max(0, min(int(sx - 90), iw - 1))
        y1 = max(0, min(int(sy - 300), ih - 1))
        y2 = max(0, min(int(sy + 10), ih - 1))
        if x2 <= x1 or y2 <= y1:
            return None
        rows = []  # 每行：白色像素 x 列表
        for yy in range(y1, y2, 3):
            xs = [xx for xx in range(x1, x2, 3)
                  if px[xx, yy][0] >= 242 and px[xx, yy][1] >= 242 and px[xx, yy][2] >= 242]
            if len(xs) >= (x2 - x1) // 3 * 0.5:  # 白色占比过半才算输入区行
                rows.append((yy, xs))
        if not rows:
            return None
        # 取最靠下的连续行带（输入区）
        band = [rows[-1]]
        for row in reversed(rows[:-1]):
            if band[-1][0] - row[0] <= 6:
                band.append(row)
            else:
                break
        mid_row = band[len(band) // 2]
        yy, xs = mid_row
        xs.sort()
        cx = xs[len(xs) // 2]
        return (int(cx), int(yy))
    except Exception:
        return None
