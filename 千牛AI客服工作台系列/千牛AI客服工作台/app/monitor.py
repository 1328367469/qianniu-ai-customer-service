"""监控引擎（后台线程）。把原 phase3_monitor 重构为可启停的引擎类。

新增能力：
  - FAQ 精确匹配优先（零成本秒回），未命中再走「文档 + LLM」兜底；
  - 单轮多客户依次处理，各自独立超时与冷却（不因一个客户卡死拖垮全体）；
  - 看门狗心跳（供 GUI 检测线程存活并自动重启）；
  - 窗口掉线检测（找不到接待中心时状态置灰并提示）；
  - 统计（接待/自动回复/转人工/FAQ命中/LLM回复）与审计落库。

安全三防线保留：禁词拦截 + DRY_RUN 干跑 + 发送闭环像素自检。
"""
import os
import sys
import time
import json
import sqlite3
import datetime
import queue
import threading
import traceback
import requests

import ctypes
import win32gui
import win32con
import win32api
from PIL import ImageGrab, ImageChops

from paths import AUDIT_DB_PATH, LOG_DIR
from mouse_kb import (click, type_unicode, keybd, paste_text, press_enter,
                      press_ctrl_enter, force_foreground)
import qn_config  # 自动 load_env
from config import get_api_key, get_env
from locator import (coords_for_rect, calibrate_via_vision, save_layout,
                     load_layout, DEFAULT_FRAC, find_send_button, derive_input_box,
                     find_input_box, verify_send_button, locate_send_via_vision,
                     button_pixel_score, detect_modal_dialog)
from vision_client import VisionClient
from chat_parse import (pick_customer_question, customer_messages,
                        latest_unanswered_customer_question)
from kb_manager import KBManager, ensure_document

TARGET_TITLE_DEFAULT = "成都爱控电子:小艾-接待中心"

SYSTEM_PROMPT = (
    "你是成都爱控电子的淘宝店客服小艾，销售工业控制产品（CAN转换器、驱动器等）。"
    "你只能依据【知识库】里的真实信息回答客户问题；知识库没有的信息，诚实告知"
    "「这个我需要和工程师确认一下，稍后给您准确答复」，不得编造参数、价格、货期。"
    "语气专业、简短、礼貌，直接给答案，禁止出现'测试''自动回复'等字样。"
)


def is_bottom_change(diff_bbox, region_height, min_bottom=0.85):
    """判断聊天区的变化是否发生在【底部】——新消息追加在聊天区最下方。

    为什么要这个判据：千牛「你还未回复该消费者…确认仍要关闭会话吗」这类
    二次确认弹窗是居中的，会与聊天区中部重叠，只做差分会被误判成
    「聊天区变化 = 已发送」（2026-09-24 13:33 实测：实际没发出去却报已发送）。
    要求变化区域的下边缘落在聊天区高度的 70% 以下，弹窗就再也蒙混不过去。
    """
    if not diff_bbox or region_height <= 0:
        return False
    return diff_bbox[3] >= region_height * min_bottom


def find_workbench_hwnd():
    """找到【我们的】工作台窗口句柄。

    注意：千牛自身也有一个窗口叫「成都爱控电子:小艾-千牛工作台」，
    标题里同样含「千牛」和「工作台」。只用标题模糊匹配会误唤回/误判重叠，
    因此必须靠 Tk 窗口类名 TkTopLevel + 标题精确匹配双重确认。
    """
    found = []

    def cb(h, _):
        try:
            cls = win32gui.GetClassName(h)
            t = win32gui.GetWindowText(h) or ""
        except Exception:
            return True
        if cls == "TkTopLevel" and "工作台" in t:
            found.append(h)
        elif t == "千牛AI客服工作台":
            found.append(h)
        return True

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        pass
    return found[0] if found else None


class SafetyError(Exception):
    pass



def safe_crop(img, box, log_fn=None, tag=""):
    """带保护的裁剪：区域反转自动纠正、越界自动收敛，杜绝
    「Coordinate 'lower' is less than 'upper'」导致的巡检崩溃。

    窗口拖动/缩放瞬间 GetWindowRect 与截图尺寸可能短暂不一致，曾经的
    直接 crop 会抛 ValueError 让整轮巡检作废。这里把异常框纠正后裁剪，
    并在纠正时打日志（留下原始框值便于排查）；无效区域返回 None。
    """
    try:
        W, H = img.size
    except Exception:
        return None
    try:
        x1, y1, x2, y2 = [int(v) for v in box]
    except Exception:
        return None
    if x2 < x1 or y2 < y1:
        if log_fn:
            log_fn(f"截图区域坐标反转已自动纠正 {tag}: ({x1},{y1},{x2},{y2})")
        x1, x2 = min(x1, x2), max(x1, x2)
        y1, y2 = min(y1, y2), max(y1, y2)
    x1, x2 = max(0, min(x1, W)), max(0, min(x2, W))
    y1, y2 = max(0, min(y1, H)), max(0, min(y2, H))
    if x2 <= x1 or y2 <= y1:
        return None
    return img.crop((x1, y1, x2, y2))


class MonitorEngine:
    def __init__(self, config, kb):
        self.config = config
        self.kb = kb
        self.log_queue = queue.Queue()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

        self.status = {
            "running": False, "window_found": False, "rect": None,
            "phase": "未启动", "last_error": "", "last_heartbeat": 0.0,
        }
        self.stats = {"handled": 0, "auto_replied": 0, "transferred": 0,
                      "faq_hits": 0, "llm_replies": 0, "dry_run": 0}
        self.replied = {}
        self.COORDS = {}
        self.CURRENT_RECT = None
        self._last_list = None
        self._pre_capture = None    # 截图前回调（临时隐藏工作台，避免遮挡千牛）
        self._post_capture = None   # 截图后回调（恢复工作台）
        self._capture_lock = threading.Lock()
        self._capture_hold_depth = 0  # 输入/发送期间保持工作台隐藏，避免遮挡点击
        self._last_vision_ts = 0.0      # 上次视觉识别时间戳（限流冷却用）
        self._list_change_ts = 0.0      # 列表最近一次变化时间戳（去抖用）
        self._vision_429_count = 0      # 连续 429 次数（触发降级提示）
        self._empty_detect_count = 0    # 连续识别无待回复客户次数（误报提示）
        self._calib_done = False        # 首次视觉标定是否已完成（窗口迟到也能补标定）
        self._last_pending_log = 0.0    # 上次「客户在冷却期」提示时间（防刷屏）
        self._last_notice_log = 0.0     # 右下角新消息通知日志节流
        self._unreplied = set()          # 未回复成功的客户（禁止切换走）
        self._unreplied_ts = {}      # 各客户被阻断的起始时间（带 TTL，防永久卡死）
        self._open_chat = (None, 0.0)   # 当前已打开聊天的客户 (name, ts)
        self._last_sent_msg = {}        # name -> (最后回复的问题, 当时客户消息条数)，用于识别新消息
        self._last_seen_msg = {}        # name -> 最近一次已识别客户问题，供人工接管后去重
        self._recheck_ts = {}           # name -> 上次冷静期复查时间（节流）
        self._reply_started = {}         # name -> 首次确认需回复的时刻（3 分钟 SLA）
        self._init_audit()

    # ============ 基础设施 ============
    def log(self, msg):
        line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}"
        try:
            print(line)
        except Exception:
            pass
        # 1) 先落盘：事后排查只认文件，不能因为队列/打印异常就把日志吞掉
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            log_file = os.path.join(LOG_DIR, datetime.datetime.now().strftime("%Y-%m-%d") + ".log")
            # 单文件超过 3MB 做软轮转：只保留最后 2000 行，避免长期运行后无限膨胀
            try:
                if os.path.exists(log_file) and os.path.getsize(log_file) > 3 * 1024 * 1024:
                    with open(log_file, encoding="utf-8", errors="ignore") as f:
                        keep = f.readlines()[-2000:]
                    with open(log_file, "w", encoding="utf-8") as f:
                        f.writelines(keep)
            except Exception:
                pass
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
        # 2) 再推给界面队列
        try:
            self.log_queue.put(line)
        except Exception:
            pass

    def _set_cooldown(self, name, seconds, reason):
        """统一设置客户冷静期（秒），并记录进入时机（便于排查漏处理）。

        内部仍以 replied_cooldown 为基准折算时间戳，保证 get 处判定逻辑不变。
        """
        cd = self.config.get("replied_cooldown", 600)
        self.replied[name] = time.time() - max(0, cd - seconds)
        self.log(f"[{name}] 进入冷静期 {int(seconds)} 秒（原因：{reason}）")

    def _reset_cooldown(self, name, reason):
        """检测到客户新消息等情况时，主动解除冷静期。"""
        left = self.replied.get(name, 0)
        self.replied.pop(name, None)
        if left:
            remain = int(left + self.config.get("replied_cooldown", 600) - time.time())
            self.log(f"[{name}] 冷静期已解除（原剩余 {max(0, remain)} 秒，原因：{reason}）")

    def clear_manual_locks(self):
        """仅供人工确认处理完草稿后调用，绝不由计时器自动调用。"""
        names = sorted(self._unreplied)
        now = time.time()
        for name in names:
            # 人工刚处理过的旧问题进入冷静期；仅新消息才再次自动回复。
            seen = self._last_seen_msg.get(name)
            if seen:
                self._last_sent_msg[name] = seen
            self.replied[name] = now
        self._unreplied.clear()
        self._unreplied_ts.clear()
        self._open_chat = (None, 0.0)
        self._reply_started.clear()
        self.log("QN-SEND-LOCK-002：已由人工确认解除锁定（%s）" %
                 ("、".join(names) if names else "无锁定会话"))
        self._set_status(phase="人工确认完成-监控可继续")
        return names

    def set_capture_hooks(self, pre, post):
        """设置截图前/后回调（GUI 用它临时隐藏/恢复工作台窗口）。"""
        self._pre_capture = pre
        self._post_capture = post

    def _hold_capture_surface(self):
        """连续截图、粘贴、发送期间保持工作台隐藏。"""
        with self._capture_lock:
            if self.config.get("hide_during_capture", False) and self._capture_hold_depth == 0 and self._pre_capture:
                self._pre_capture()
            self._capture_hold_depth += 1

    def _release_capture_surface(self):
        with self._capture_lock:
            self._capture_hold_depth = max(0, self._capture_hold_depth - 1)
            if self.config.get("hide_during_capture", False) and self._capture_hold_depth == 0 and self._post_capture:
                self._post_capture()

    def capture_win(self, rect):
        """截图千牛窗口：截图前隐藏工作台、截图后恢复，避免工作台遮挡截图内容。"""
        with self._capture_lock:
            hidden_here = False
            if self.config.get("hide_during_capture", False) and self._pre_capture and self._capture_hold_depth == 0:
                try:
                    self._pre_capture()
                    time.sleep(0.12)  # 等窗口隐藏生效
                    hidden_here = True
                except Exception:
                    pass
            try:
                l, t, r, b = [int(v) for v in rect]
                if r <= l or b <= t:
                    # 窗口拖动/最小化瞬间可能拿到退化矩形，直接返回空
                    return None
                return ImageGrab.grab((l, t, r, b))
            except ValueError as e:
                # 区域反转等异常：记录 rect 便于排查，不炸巡检
                try:
                    self.log(f"截图失败 rect={rect}: {e}")
                except Exception:
                    pass
                return None
            finally:
                if hidden_here and self._post_capture:
                    try:
                        self._post_capture()
                    except Exception:
                        pass

    def drain_logs(self):
        out = []
        while True:
            try:
                out.append(self.log_queue.get_nowait())
            except queue.Empty:
                break
        return out

    def get_status(self):
        with self._lock:
            return dict(self.status)

    def get_stats(self):
        with self._lock:
            return dict(self.stats)

    def _set_status(self, **kw):
        with self._lock:
            self.status.update(kw)

    def _init_audit(self):
        with sqlite3.connect(AUDIT_DB_PATH) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT, customer TEXT, question TEXT, reply TEXT,
                mode TEXT, sent INTEGER)""")

    def _audit(self, customer, question, reply, mode, sent):
        try:
            with sqlite3.connect(AUDIT_DB_PATH) as c:
                c.execute("INSERT INTO audit(ts,customer,question,reply,mode,sent) VALUES(?,?,?,?,?,?)",
                          (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                           customer, question, reply, mode, 1 if sent else 0))
        except Exception:
            pass

    def dpi_aware(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()

    def find_reception(self):
        title = self.config.get("target_title", TARGET_TITLE_DEFAULT)
        res = []
        def cb(h, a):
            if win32gui.IsWindowVisible(h) and title in win32gui.GetWindowText(h):
                res.append(h)
        win32gui.EnumWindows(cb, res)
        return res[0] if res else None

    def bring_front(self, h):
        for _ in range(3):
            if win32gui.GetForegroundWindow() == h:
                return True
            try:
                # 只在最小化时才还原；无条件 SW_RESTORE 会把最大化的千牛
                # 打回小窗，屏幕上表现为窗口猛跳/闪烁
                if win32gui.IsIconic(h):
                    win32gui.ShowWindow(h, win32con.SW_RESTORE)
                    time.sleep(0.2)
                win32gui.SetWindowPos(h, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
            except Exception:
                pass
            time.sleep(0.3)
            try:
                import win32com.client
                win32com.client.Dispatch("WScript.Shell").AppActivate(h)
            except Exception:
                pass
            time.sleep(0.5)
        return win32gui.GetForegroundWindow() == h

    def normalize_window(self, h, mode="maximize"):
        """规整千牛窗口，消除位置/尺寸随机性（坐标稳定的前提）。

        实测（2026-09-24，1920x1200 单屏）：千牛接待中心【最小宽度被锁死在
        1638px】，请求 1400/1200/960/800 全部被拒——所以 split(左半屏 960)
        从来没真正生效过，工作台必然与千牛重叠、污染截图。
        因此默认改为 maximize：最大化后窗口恒为屏幕可用区、位置恒为 (0,0)，
        尺寸确定 + 不再受最小宽度限制（1920 > 1638，最大化可成功）。
        代价是工作台必须隐藏到后台（否则遮挡+污染截图），由 GUI 的
        「隐藏到后台」按钮 + 二次启动唤回机制配合。
        """
        try:
            if win32gui.IsIconic(h):
                win32gui.ShowWindow(h, win32con.SW_RESTORE)
                time.sleep(0.3)
            if mode == "maximize":
                win32gui.ShowWindow(h, win32con.SW_MAXIMIZE)
            elif mode == "split":
                sw = win32api.GetSystemMetrics(0)
                sh = win32api.GetSystemMetrics(1)
                win32gui.ShowWindow(h, win32con.SW_RESTORE)
                win32gui.SetWindowPos(h, win32con.HWND_TOP, 0, 0, int(sw * 0.5), sh,
                                      win32con.SWP_SHOWWINDOW)
            else:
                win32gui.ShowWindow(h, win32con.SW_RESTORE)
        except Exception:
            pass
        time.sleep(0.8 if mode == "maximize" else 0.6)
        return win32gui.GetWindowRect(h)

    # ============ 坐标 ============
    def _ensure_layout(self, rect):
        """首次视觉标定（幂等，只做一次）。

        之前标定只在引擎启动时做——若启动时千牛还没开（日志显示"未找到接待
        中心"），窗口后来才出现，layout.json 就永远不会生成，坐标全程回退
        DEFAULT_FRAC（开发机窗口的比例），在真实窗口尺寸下会系统性偏移。
        改为：窗口首次就位时（无论早晚）都补一次标定。
        """
        l, tp, r, b = rect
        W, H = r - l, b - tp
        if self._calib_done:
            return
        self._calib_done = True
        lay = load_layout()
        if lay:
            # 聊天区必须避开底部输入框；输入框草稿会被视觉模型误识别为店铺消息。
            cr = lay.get("chat_region")
            if isinstance(cr, list) and len(cr) == 4 and float(cr[3]) != 0.72:
                lay = dict(lay)
                lay["chat_region"] = [cr[0], cr[1], cr[2], 0.72]
                try:
                    save_layout(lay)
                except Exception:
                    pass
                self.log("聊天区标定已调整到 72%，排除底部输入框草稿")
            # 尺寸漂移检查：标定是在某个窗口尺寸下做的，切到最大化/换分辨率后
            # 归一化比例虽仍可用，但「贴边元素」（发送按钮、输入行）会系统性偏移。
            # 尺寸变化超过 5% 就作废重标（可关：recalibrate_on_resize=false）。
            w0, h0 = (lay.get("_win_size") or [0, 0])[:2]
            if (self.config.get("recalibrate_on_resize", True) and
                    (not w0 or not h0 or
                     abs(w0 - W) / float(max(1, W)) > 0.05 or
                     abs(h0 - H) / float(max(1, H)) > 0.05)):
                self.log(f"窗口尺寸变化 {w0}x{h0} → {W}x{H}，标定作废，重新标定")
                lay = None
            else:
                self.log(f"已加载 layout.json 标定（{w0}x{h0}），跳过视觉标定")
                return
        if not get_api_key():
            self.log("未配置 API Key，跳过视觉标定（使用默认比例坐标）")
            return
        self.log("未找到有效 layout.json，执行首次视觉标定...")
        try:
            img = self.capture_win(rect)
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_calib.png")
            img.save(p)
            frac = calibrate_via_vision(p, get_api_key())
            frac = frac or DEFAULT_FRAC
            frac["_win_size"] = [W, H]          # 记录标定时的窗口尺寸
            save_layout(frac)
            self.log(f"标定完成（{W}x{H}）：{'视觉结果' if frac.get('chat_region') != DEFAULT_FRAC.get('chat_region') else '默认比例(视觉失败)'}")
        except Exception as e:
            self.log(f"视觉标定异常，使用默认比例: {e}")

    def refresh_coords(self, rect, win_img=None):
        self.CURRENT_RECT = rect
        self.COORDS.update(coords_for_rect(rect, load_layout() or DEFAULT_FRAC))
        if win_img is None:
            l, t, r, b = rect
            win_img = self.capture_win((l, t, r, b))
        if win_img is not None:
            sb = find_send_button(win_img, rect)
            if sb:
                self.COORDS["send_btn"] = sb
                self.COORDS["input_box"] = derive_input_box(sb, rect)
        return self.COORDS

    # ============ 视觉识别 ============
    def _vision(self, img, prompt):
        provider = get_env("VISION_PROVIDER", "qwen-vl").strip().lower()
        if provider == "ollama":
            model = get_env("VISION_MODEL", "qwen2.5-vl:3b")
            vc = VisionClient("ollama", "", model)
        else:
            api_key = get_api_key()
            if not api_key:
                self.log("视觉识别跳过：未配置 API Key")
                return None
            model = get_env("VISION_MODEL", "qwen-vl-plus")
            vc = VisionClient("qwen-vl", api_key, model)
        # 单次视觉调用最多占用 25 秒，给读取、FAQ/LLM 和发送确认保留时间。
        vc.request_timeout = min(25, max(8, int(self.config.get("customer_timeout", 30))))
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_tmp_poll.png")
        img.save(p)

        text = None
        max_attempts = max(1, int(self.config.get("vision_max_attempts", 1)))
        for attempt in range(1, max_attempts + 1):
            try:
                text = vc.analyze(p, prompt)
                break
            except Exception as e:
                msg = str(e)
                # 429 / 频率 / 配额限制：退避后重试
                if "429" in msg or "rate" in msg.lower() or "频率" in msg or "quota" in msg.lower() or "限流" in msg:
                    self._vision_429_count += 1
                    wait = 6 * attempt
                    self.log(f"视觉识别触发频率限制(429)第{self._vision_429_count}次，{wait}秒后重试({attempt}/{max_attempts})")
                    if self._vision_429_count >= 2:
                        self.log("⚠ 连续 429 限流：建议配置页切换「视觉模式=ollama」（本地零限流），或增大 vision_cooldown")
                    time.sleep(wait)
                elif attempt < max_attempts:
                    self.log(f"视觉识别失败({provider})第{attempt}次: {msg[:120]}，1.5秒后重试")
                    time.sleep(1.5)
                else:
                    self.log(f"视觉识别失败({provider}): {msg[:200]}")
        if text is not None:
            self._vision_429_count = 0  # 识别成功，清零连续 429 计数
        try:
            os.remove(p)
        except Exception:
            pass
        if text is None:
            return None
        try:
            return json.loads(text[text.find("{"):text.rfind("}") + 1])
        except Exception:
            self.log("视觉识别返回非JSON，解析失败")
            return None

    def vision_detect(self, list_img):
        prompt = ("这是千牛接待中心左侧客户列表截图。请返回JSON："
                  '{"customers":[{"name":"客户名","status":"待回复|已回复",'
                  '"list_y":该客户列表项中心的大致Y坐标(0~1归一化)"}]}。只输出JSON。')
        return self._vision(list_img, prompt)

    def vision_read(self, chat_img):
        # 提示词必须讲清左右布局并约束发送方：否则模型会把店铺侧（人工客服/
        # 机器人）的最后一条回复当成"客户提问"——2026-09-24 实测 Bug：
        # 客服回了「有什么需要」，机器人把它当问题又答了一遍。
        prompt = (
            "这是千牛（淘宝卖家）聊天窗口截图。消息布局规则："
            "客户（买家）发的消息气泡靠【左】侧、白底、头像在气泡左侧；"
            "店铺发的消息（人工客服或机器人小艾）气泡靠【右】侧、彩底、头像在气泡右侧、"
            "上方常标注店铺客服名如「成都爱控电子小艾」；"
            "系统提示（时间、邀请评价等）是居中的一行灰色小字。"
            "注意：窗口顶部的客户昵称行、商品标题栏、『系统预估…』提示条"
            "以及底部的输入框、输入框草稿、发送按钮都不是聊天消息，绝对不要输出。"
            "请逐条列出聊天记录里最近的消息（按时间先后，最多8条），"
            "每条标注发送方 side（customer=客户/shop=店铺或客服或机器人/system=系统）"
            "和原文 text。必须根据气泡左右位置和头像位置判断发送方，不要只看内容。"
            "只输出JSON："
            '{"messages":[{"side":"customer|shop|system","text":"消息原文"}]}'
        )
        return self._vision(chat_img, prompt)

    # ============ 回复生成 ============
    def final_send_guard(self, text):
        if not text or not text.strip():
            raise SafetyError("拒绝发送：回复内容为空")
        low = text.lower()
        for w in self.config.get("forbidden_words", []):
            if str(w).lower() in low:
                raise SafetyError(f"拒绝发送：回复含禁词「{w}」")
        if len(text) > 800:
            raise SafetyError("拒绝发送：回复过长")
        return True

    def _llm(self, question, doc):
        api_key = get_api_key()
        model = get_env("LLM_MODEL", "qwen-plus")
        url = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {api_key}"},
                              json={"model": model,
                                    "messages": [
                                        {"role": "system", "content": SYSTEM_PROMPT + "\n【知识库】\n" + doc},
                                        {"role": "user", "content": question}],
                                    "temperature": 0.3, "max_tokens": 300},
                              timeout=25)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            self.log(f"LLM调用失败: {e}")
            return None

    def gen_reply(self, question):
        """返回 (reply, mode)。mode ∈ faq|llm|transfer。"""
        # 1) FAQ 精确匹配（零成本）
        hit = self.kb.match_faq(question, self.config.get("faq_threshold", 0.55))
        if hit:
            answer, score = hit
            with self._lock:
                self.stats["faq_hits"] += 1
            return answer, "faq"
        # 2) 文档 + LLM 兜底
        doc = self.kb.get_document()
        if not get_api_key() or not self.kb.has_document():
            return None, "transfer"
        reply = self._llm(question, doc)
        if reply is None:
            return None, "transfer"
        with self._lock:
            self.stats["llm_replies"] += 1
        return reply, "llm"

    # ============ 发送 ============
    def _locate_send_and_input(self, rect):
        """发送前动态重新定位发送按钮 + 输入框。三级策略，且【不做无校验的盲点】。

        1) 本地像素法找最右侧彩色块（零成本）；
        2) 用 button_pixel_score 硬校验：该点必须是饱和彩色，否则视为误判
           （千牛底部「关闭」是白底灰字，彩色占比≈0，一定会被拒）；
        3) 校验不过 → 视觉模型兜底定位，并把结果写回 layout.json 供后续复用；
        4) 仍失败 → 复用上次成功定位的坐标，但同样必须先通过像素校验。

        任何一级都拿不到「通过校验」的坐标就返回 (None, None) 放弃发送。
        原因：比例坐标失准时曾把「关闭」当「发送」点掉，触发千牛
        「你还未回复该消费者…确认仍要关闭会话吗」弹窗，直接打断人工接待——
        宁可漏发一条，也不能误关会话。
        """
        l, tp, r, b = rect
        W, H = r - l, b - tp
        ratio = self.config.get("send_btn_color_ratio", 0.30)
        img = None
        try:
            img = self.capture_win((l, tp, r, b))
        except Exception as e:
            self.log(f"按钮定位前截图失败: {e}")

        # 1) 像素法 + 硬校验
        if img is not None:
            try:
                sb = find_send_button(img, rect)
                if sb and verify_send_button(img, sb, ratio):
                    ib = find_input_box(img, rect, sb) or derive_input_box(sb, rect)
                    self.COORDS["send_btn"] = sb
                    self.COORDS["input_box"] = ib
                    self.log(f"发送按钮已定位(像素法，校验通过) send={sb} input={ib}")
                    return sb, ib
                if sb:
                    self.log(f"像素法定位 send={sb} 未通过彩色校验"
                             f"(占比={button_pixel_score(img, sb):.2f})，疑似误判到「关闭」按钮，改用视觉定位")
            except Exception as e:
                self.log(f"按钮定位异常: {e}")

            # 2) 视觉兜底（仅像素法失败时调用，低频）
            try:
                if get_api_key():
                    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_send_locate.png")
                    img.save(p)
                    frac = locate_send_via_vision(p, get_api_key())
                    if frac:
                        sb = (int(frac[0] * W), int(frac[1] * H))
                        if verify_send_button(img, sb, ratio):
                            ib = find_input_box(img, rect, sb) or derive_input_box(sb, rect)
                            self.COORDS["send_btn"] = sb
                            self.COORDS["input_box"] = ib
                            lay = load_layout() or dict(DEFAULT_FRAC)
                            lay["send_btn"] = [frac[0], frac[1]]
                            try:
                                save_layout(lay)
                            except Exception:
                                pass
                            self.log(f"发送按钮已定位(视觉兜底，校验通过) send={sb} input={ib}")
                            return sb, ib
                        self.log(f"视觉定位 {sb} 仍未通过彩色校验，放弃本轮发送")
            except Exception as e:
                self.log(f"视觉定位发送按钮异常: {e}")

        # 3) 复用上次坐标，同样必须先校验
        sb = self.COORDS.get("send_btn")
        if sb and img is not None and verify_send_button(img, sb, ratio):
            ib = find_input_box(img, rect, sb) or self.COORDS.get("input_box") or derive_input_box(sb, rect)
            self.log(f"复用上次定位的发送按钮（像素校验通过）send={sb}")
            return sb, ib

        self.log("发送按钮定位失败：像素法与视觉法均未通过彩色校验，"
                 "放弃本轮发送（绝不盲点，避免误触「关闭会话」）")
        return None, None

    def _paste_into_input(self, rect, reply, candidates):
        """逐个候选点尝试「点击输入框 → 剪贴板粘贴」并用动态区域差分自检。

        为什么不用 type_unicode 逐字输入：千牛是 Qt 自绘输入框，叠加中文输入法
        环境时 KEYEVENTF_UNICODE 事件常被吞（2026-09-24 实测：输入区始终为空）。
        剪贴板 Ctrl+V 是原子粘贴，不依赖 IME，可靠性远高于逐字输入。
        为什么用动态校验区：全局 input_region 来自比例标定，窗口布局变化时会
        失准导致「明明粘贴成功却判失败」；改为校验点击点周边 ±260x±90 的区域，
        贴哪儿验哪儿。
        """
        l, tp, r, b = rect
        W, H = r - l, b - tp
        cfgd = self.config
        for (cx, cy) in candidates:
            if not (0 <= cx < W and 0 <= cy < H):
                continue
            click(l + cx, tp + cy)
            time.sleep(0.5)
            before = self.capture_win(rect)
            # 先清空输入框再粘贴：避免人工留下的草稿被拼进机器人回复一起发出
            back = paste_text(reply, clear_first=cfgd.get("clear_draft_before_paste", True))
            time.sleep(0.8)
            typed = self.capture_win(rect)
            if back != reply:
                self.log("警告：剪贴板回读与待发内容不一致（可能被其他程序占用）")
            if before is None or typed is None:
                self.log(f"候选输入点({cx},{cy})截图失败无法自检，尝试下一个候选点")
                continue
            # 动态校验区：以点击点为中心的一块区域
            dyn = (max(0, cx - 260), max(0, cy - 90), min(W, cx + 260), min(H, cy + 60))
            d_before = safe_crop(before, dyn, self.log, tag=f"dyn@{cx},{cy}")
            d_typed = safe_crop(typed, dyn, self.log, tag=f"dyn@{cx},{cy}")
            if d_before is not None and d_typed is not None and \
                    ImageChops.difference(d_before.convert("RGB"),
                                          d_typed.convert("RGB")).getbbox():
                return (cx, cy)
            self.log(f"候选输入点({cx},{cy})粘贴后无变化，尝试下一个候选点")
        return None

    def _has_modal(self, rect, tag=""):
        """当前窗口是否弹出了居中的模态确认框。返回 (True/False, 弹窗bbox)。"""
        try:
            img = self.capture_win(rect)
            if img is None:
                return False, None
            box = detect_modal_dialog(img, rect)
            return (box is not None), box
        except Exception as e:
            self.log(f"弹窗检测异常({tag}): {e}")
            return False, None

    def _dismiss_modal(self, rect, tag=""):
        """若弹窗存在则按 ESC 取消（等同点「保留」），返回是否处理过弹窗。"""
        has, box = self._has_modal(rect, tag)
        if not has:
            return False
        self.log(f"⚠ 检测到千牛二次确认弹窗 bbox={box}（{tag}）——按 ESC 取消，"
                 f"绝不点「关闭会话」")
        keybd(win32con.VK_ESCAPE, True); time.sleep(0.05)
        keybd(win32con.VK_ESCAPE, False); time.sleep(0.6)
        self._set_status(phase="检测到关闭会话弹窗-已按ESC取消")
        return True

    def send_reply(self, rect, reply):
        l, tp, r, b = rect
        W, H = r - l, b - tp
        cfgd = self.config
        cr = self.COORDS["chat_region"]
        self.final_send_guard(reply)                      # 防线1：禁词拦截

        # 1) 清理弹窗 + 确保窗口前台（焦点管理）
        keybd(win32con.VK_ESCAPE, True); time.sleep(0.05)
        keybd(win32con.VK_ESCAPE, False); time.sleep(0.3)
        h = self.find_reception()
        if h:
            self.bring_front(h)
            time.sleep(0.3)

        # 2) 动态定位发送按钮 + 输入框（每次发送前重新定位）
        sb, ib = self._locate_send_and_input(rect)
        if not sb or not ib:
            self.log("发送失败：无法定位发送按钮")
            return False
        # 安全校验：定位结果必须落在窗口内，越界说明按钮识别到了别的窗口/区域
        if not (0 <= sb[0] < W and 0 <= sb[1] < H):
            self.log(f"发送失败：发送按钮坐标越界 rect={rect} send={sb}，"
                     f"疑似识别到窗口外元素，本轮放弃")
            return False

        # 3) 输入：候选点 = 像素法定位输入区 → 视觉推导点 → input_region 中心
        #    先存一份「粘贴前」的基线截图：输入框为空的样子，作为发送成功的对照
        base = self.capture_win(rect)
        ir = self.COORDS.get("input_region")
        candidates = []
        # 千牛不同布局的编辑区高度差异很大：有时输入区紧贴发送按钮，
        # 有时上方还有较高工具栏。优先探测发送按钮附近的多个点，
        # 避免固定 -170px 落到聊天区导致“粘贴无变化”。
        for yoff in (42, 58, 78, 100, 125):
            for xfrac in (0.22, 0.32, 0.42):
                candidates.append((int(sb[0] - xfrac * W), int(sb[1] - yoff)))
        try:
            img2 = self.capture_win(rect)
            if img2 is not None:
                vfb = find_input_box(img2, rect, sb)
                if vfb:
                    candidates.append(vfb)
                    self.log(f"输入区像素定位: {vfb}")
        except Exception:
            pass
        candidates += [ib, self.COORDS.get("input_box")]
        if ir:
            candidates.append(((ir[0] + ir[2]) // 2, (ir[1] + ir[3]) // 2))
        seen, uniq = set(), []
        for c in candidates:
            if c and c not in seen:
                seen.add(c)
                uniq.append(c)
        hit = self._paste_into_input(rect, reply, uniq)
        if not hit:
            self.log("发送中止：所有候选输入点粘贴后均无变化（焦点可能被弹窗/其他窗口占用），需人工接管")
            self._set_status(phase="发送失败-请人工接管")
            return False

        # 记录粘贴成功后的整窗截图，作为发送前后对比基线
        typed = self.capture_win(rect)
        if typed is None:
            self.log("发送中止：截图失败，无法执行发送自检（保守起见不发送）")
            return False
        # 动态输入区：粘贴成功的那个点周边。发送成功后输入框会被清空，
        # 「输入框文字消失」是比聊天区差分更可靠的发送成功信号。
        hx, hy = hit
        dyn_in = (max(0, hx - 260), max(0, hy - 90), min(W, hx + 260), min(H, hy + 60))

        # 4) 发送
        #    默认走【键盘发送】。原因：千牛底部「关闭」与「发送」按钮中心相距仅
        #    ~95px（实测 关闭873 / 发送968），任何坐标漂移都可能误点关闭、
        #    触发「确认仍要关闭会话吗」弹窗。回车键发送则完全没有这个风险——
        #    整个流程只剩「点输入框」一个点击目标，而输入框是大面积白色区域。
        method = cfgd.get("send_method", "keyboard")
        hotkey = cfgd.get("send_hotkey", "enter")
        for attempt in range(1, 4):
            if attempt > 1:
                # 上一次没发出去：先按 ESC 关掉可能的弹窗，再换一种方式重试。
                keybd(win32con.VK_ESCAPE, True); time.sleep(0.05)
                keybd(win32con.VK_ESCAPE, False); time.sleep(0.6)
                if method == "button":
                    sb2, _ = self._locate_send_and_input(rect)
                    if sb2:
                        sb = sb2
                    elif attempt <= 2:
                        self.log(f"第 {attempt} 次尝试：发送按钮重新定位/校验失败"
                                 f"（疑似弹窗遮挡），停止点击，改由人工处理")
                        break
            how = ""
            if method == "keyboard":
                if attempt == 1:
                    press_enter() if hotkey == "enter" else press_ctrl_enter()
                    how = "回车键" if hotkey == "enter" else "Ctrl+回车"
                elif attempt == 2:
                    press_ctrl_enter() if hotkey == "enter" else press_enter()
                    how = "Ctrl+回车" if hotkey == "enter" else "回车键"
                else:
                    sb2, _ = self._locate_send_and_input(rect)
                    if not sb2:
                        self.log("第 3 次尝试：发送按钮定位/校验失败，停止并交人工处理")
                        break
                    click(l + sb2[0], tp + sb2[1])
                    how = "点击发送按钮(兜底)"
            else:
                # button 模式始终只点击经过校验的真实发送按钮。
                if attempt > 1:
                    sb3, _ = self._locate_send_and_input(rect)
                    if not sb3:
                        self.log(f"第 {attempt} 次尝试：发送按钮重新定位失败，停止点击并保持当前会话")
                        break
                    sb = sb3
                click(l + sb[0], tp + sb[1]); how = "点击发送按钮"
            self.log(f"第 {attempt} 次发送尝试：{how}")
            time.sleep(2.0)
            sent = self.capture_win(rect)
            if sent is None:
                self.log(f"第 {attempt} 次发送尝试后截图失败，稍候重试...")
                time.sleep(1.0)
                continue
            in_b = safe_crop(typed, dyn_in, self.log, tag="dyn_in")
            in_a = safe_crop(sent, dyn_in, self.log, tag="dyn_in")
            ch_b = safe_crop(typed, cr, self.log, tag="chat_region")
            ch_a = safe_crop(sent, cr, self.log, tag="chat_region")
            # 正确判据：发送成功后输入框回到「粘贴前的空状态」。
            # （旧实现拿「粘贴后」当基线判「无变化=已清空」，极性反了：
            #   点了没反应时反而会误报已发送。）
            in_base = safe_crop(base, dyn_in, self.log, tag="dyn_in_base") if base is not None else None
            input_cleared = (in_base is not None and in_a is not None and
                             not ImageChops.difference(in_base.convert("RGB"),
                                                       in_a.convert("RGB")).getbbox())
            # 聊天区变化必须发生在【底部】才算数：新消息追加在聊天区最下方；
            # 而「确认关闭会话」这类弹窗居中，会与聊天区中部重叠，曾导致
            # 「实际没发出去却判定已发送」的严重误判（2026-09-24 13:33 实测）。
            chat_changed = False
            if ch_b is not None and ch_a is not None:
                bb = ImageChops.difference(ch_b.convert("RGB"),
                                           ch_a.convert("RGB")).getbbox()
                chat_changed = is_bottom_change(bb, ch_b.size[1])
            if input_cleared or chat_changed:
                # 复查：弹窗居中会与聊天区中部重叠，曾造成「实际没发出去却判成功」。
                # 只要弹窗在，就认定本次没有发送成功。
                if self._dismiss_modal(rect, tag="发送后复查"):
                    self.log("发送判定被撤销：点击后弹出了确认弹窗，视为未发送成功")
                    return False
                self.log(f"已发送（{len(reply)}字），第 {attempt} 次尝试成功"
                         f"（{'输入框已清空' if input_cleared else '聊天区底部变化'}）")
                h2 = self.find_reception()
                if h2:
                    self._unset_topmost(h2)
                return True
            self.log(f"第 {attempt} 次发送尝试后未见发送迹象，稍候重试...")
            time.sleep(1.0)

        self.log("发送失败：重试 3 次后聊天区仍无变化，需人工确认（输入框内容已保留）")
        h2 = self.find_reception()
        if h2:
            self._unset_topmost(h2)
        self._set_status(phase="发送失败-请人工接管")
        return False

    def _unset_topmost(self, h):
        """发送流程结束后把千牛从置顶链里摘掉，避免它一直压在别的窗口上。"""
        try:
            win32gui.SetWindowPos(h, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
        except Exception:
            pass

    # ============ 主循环 ============
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.dpi_aware()
        ensure_document()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._set_status(running=True, phase="启动中")

    def stop(self):
        self._stop.set()
        self._set_status(running=False, phase="已停止")

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def _warn_if_workbench_covers(self, rect):
        """工作台窗口压在千牛上会污染截图（截图是抓屏幕区域），启动时提醒一次。"""
        try:
            wb = find_workbench_hwnd()
            if not wb or win32gui.IsIconic(wb) or not win32gui.IsWindowVisible(wb):
                return
            r2 = win32gui.GetWindowRect(wb)
            ox = max(0, min(rect[2], r2[2]) - max(rect[0], r2[0]))
            oy = max(0, min(rect[3], r2[3]) - max(rect[1], r2[1]))
            if ox > 0 and oy > 0:
                if self.config.get("hide_during_capture", False):
                    self.log(f"⚠ 工作台窗口与千牛重叠 {ox}x{oy}px——截图会把工作台截进去，"
                             "将按配置在截图期间临时隐藏")
                else:
                    self.log(f"⚠ 工作台窗口与千牛重叠 {ox}x{oy}px——请将工作台拖到第二屏/千牛右侧空白区，"
                             "当前不会自动隐藏或闪烁")
        except Exception:
            pass

    def _run(self):
        self.log("=== 监控引擎启动 ===")
        self._set_status(phase="初始化窗口")
        h = self.find_reception()
        if not h:
            self._set_status(phase="未找到接待中心，等待中")
            self.log("未找到接待中心窗口，请先登录千牛并打开接待中心")
        else:
            self.normalize_window(h, mode=self.config.get("window_mode", "maximize"))
            self.bring_front(h)
            rect = win32gui.GetWindowRect(h)
            self._ensure_layout(rect)
            self.refresh_coords(rect)
            self._set_status(rect=rect, window_found=True, phase="运行中")
            self.log(f"窗口已就绪 rect={rect}（{rect[2]-rect[0]}x{rect[3]-rect[1]}），"
                     f"坐标 send={self.COORDS.get('send_btn')}")
            self._warn_if_workbench_covers(rect)

        while not self._stop.is_set():
            self._set_status(last_heartbeat=time.time())
            try:
                self._process_once()
            except Exception as e:
                self._set_status(last_error=str(e)[:120])
                self.log(f"巡检异常(跳过本轮): {e}")
                traceback.print_exc()
            self._stop.wait(self.config.get("poll_interval", 3.0))
        self._set_status(running=False, phase="已停止")
        self.log("=== 监控引擎已停止 ===")

    @staticmethod
    def _significant_change(prev_crop, cur_crop, min_area):
        """判断列表区域是否有「显著」变化（变化面积 ≥ min_area 像素）。

        过滤窗口重绘、鼠标悬停高亮、滚动条微动等微小抖动造成的误报——
        这些只引起几十像素的差异，而新消息会让列表项气泡/角标显著变化。
        """
        diff = ImageChops.difference(prev_crop.convert("RGB"), cur_crop.convert("RGB"))
        bbox = diff.getbbox()
        if bbox is None:
            return False
        area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
        return area >= min_area

    def _process_once(self):
        cfgd = self.config
        h = self.find_reception()
        if not h:
            self._set_status(window_found=False, phase="窗口丢失，等待千牛接待中心")
            return
        self._set_status(window_found=True)
        rect = win32gui.GetWindowRect(h)
        self._ensure_layout(rect)   # 窗口迟到出现时在这里补标定（幂等，只做一次）
        # 窗口位置只在引擎启动时规整一次（分屏）；之后用户手动拖动千牛时
        # 不再强行搬回——那样会反复抢焦点、打断人工操作。坐标全部按当前
        # rect 比例自适应，窗口在哪都能正常工作。
        if rect != self.CURRENT_RECT:
            self.refresh_coords(rect)
            self._set_status(rect=rect, phase="运行中")
        l, tp, r, b = rect
        # 单屏时浮窗可能几何上覆盖千牛右侧。将浮窗降到后面并把千牛置前，
        # 不隐藏窗口、不闪烁，避免浮窗文字被 OCR 当成客户名。
        self._lower_workbench_for_capture(h)
        # 屏幕截图是全屏合成结果；若其他窗口抢到前台，OCR 可能把 Codex/WPS
        # 等窗口识别成客户。宁可跳过本轮，也不允许基于错误窗口生成或发送。
        if win32gui.GetForegroundWindow() != h:
            self.log("QN-CAPTURE-001：千牛未处于前台，拒绝截图识别，等待下一轮")
            return
        img = self.capture_win((l, tp, r, b))
        if img is None:
            return  # 截图失败（窗口拖动/最小化瞬间），下轮再试
        list_abs = self.COORDS.get("list_region")
        if not list_abs:
            self.refresh_coords(rect, win_img=img)
            list_abs = self.COORDS["list_region"]

        prev_crop = safe_crop(self._last_list, list_abs, self.log, tag="list_region") \
            if self._last_list is not None else None
        cur_crop = safe_crop(img, list_abs, self.log, tag="list_region")
        if self._last_list is None or prev_crop is None or cur_crop is None:
            changed = True
        else:
            changed = self._significant_change(prev_crop, cur_crop,
                                               cfgd.get("list_diff_area", 500))
        self._last_list = img
        now = time.time()
        # 千牛右下角“1个账号-1个联系人”蓝色通知是高优先级提示。
        # 它只负责提前触发列表复查，客户身份/正文仍必须由聊天区视觉识别确认。
        if self._has_new_message_notice(img):
            self._list_change_ts = now
            if now - self._last_notice_log > 30:
                self._last_notice_log = now
                self.log("检测到千牛右下角新消息通知，立即复查待回复列表")
        if changed:
            self._list_change_ts = now

        # ---- 视觉识别触发控制：去抖 + 冷却（防 429 限流）----
        if not self._list_change_ts:
            return  # 从未变化过
        # 去抖：列表需稳定 list_debounce 秒；期间仍在变则继续等下一轮
        if now - self._list_change_ts < cfgd.get("list_debounce", 1.5):
            return
        # 冷却：两次视觉识别最小间隔 vision_cooldown 秒
        if now - self._last_vision_ts < cfgd.get("vision_cooldown", 8.0):
            return
        self._last_vision_ts = now

        list_img = safe_crop(img, list_abs, self.log, tag="list_region")
        if list_img is None:
            return
        data = self.vision_detect(list_img)
        if not data:
            self.log("视觉识别失败/无Key，跳过本轮")
            return
        customers = [c for c in data.get("customers", []) if c.get("status") == "待回复"]
        customers = customers[:cfgd.get("max_concurrent", 5)]
        if not customers:
            # 无待回复客户：多为列表微小变化误报，不刷屏；连续空结果给一次提示
            self._empty_detect_count = getattr(self, "_empty_detect_count", 0) + 1
            if self._empty_detect_count == 3:
                self.log(f"连续 3 次识别无待回复客户：列表变化多为误报，建议调大 list_diff_area（当前 {cfgd.get('list_diff_area', 500)}）")
            return
        self._empty_detect_count = 0
        # 过滤掉冷却期客户（刚回复过 / 发送失败等人工接管中）：
        # 不过滤的话，客户一直挂在列表里，每轮都会重复调视觉，白烧额度
        now_c = time.time()
        cd = cfgd.get("replied_cooldown", 600)
        # 分流：不在冷却期的直接处理；冷却期客户若「列表在其进入冷却期之后
        # 又发生了显著变化」则做一次复查——客户可能发了新消息，冷却期应重置，
        # 不能因为遗留标记漏掉新消息。复查每客户至少间隔 45 秒（省额度）。
        pending, recheck = [], []
        for c in customers:
            nm = c.get("name", "?")
            if self.replied.get(nm, 0) + cd <= now_c:
                pending.append(c)
            elif (self._list_change_ts > self.replied.get(nm, 0)
                  and now_c - self._recheck_ts.get(nm, 0) > 45):
                self._recheck_ts[nm] = now_c
                recheck.append(c)
        if not pending and not recheck:
            if now_c - self._last_pending_log > 60:
                self._last_pending_log = now_c
                names = "、".join(c.get("name", "?") for c in customers)
                self.log(f"{len(customers)} 个客户均在冷却期且无新消息迹象（{names}），暂不处理")
            # 拉长下次视觉识别的间隔，避免冷却期内反复烧额度
            self._last_vision_ts = now_c + 20
            return
        if pending:
            self.log(f"识别到 {len(pending)} 个待回复客户")
        for c in pending + recheck:
            if self._stop.is_set():
                break
            self._handle_customer(c, rect, img)

    def _lower_workbench_for_capture(self, reception_hwnd):
        try:
            wb = find_workbench_hwnd()
            if not wb or not win32gui.IsWindowVisible(wb):
                return
            win32gui.SetWindowPos(wb, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOSIZE |
                                  win32con.SWP_NOACTIVATE)
            self.bring_front(reception_hwnd)
            # Windows 前台锁定策略可能让普通 SetForegroundWindow/AppActivate
            # 只改变 Z 序而不改变焦点；用 ALT 技巧再尝试一次，避免截图抓到工作台。
            if win32gui.GetForegroundWindow() != reception_hwnd:
                force_foreground(reception_hwnd)
        except Exception:
            pass

    @staticmethod
    def _has_new_message_notice(img):
        """检测右下角蓝色新消息通知，仅作加速信号，不把它当客户正文。"""
        try:
            w, h = img.size
            x1, x2 = int(w * 0.70), w - 3
            y1, y2 = int(h * 0.78), h - 3
            px = img.convert("RGB").load()
            blue = 0
            for yy in range(y1, y2, 4):
                for xx in range(x1, x2, 4):
                    r, g, b = px[xx, yy]
                    if b > 150 and b > r * 1.25 and b > g * 1.05:
                        blue += 1
            return blue >= 180
        except Exception:
            return False

    def _handle_customer(self, c, rect, img):
        cfgd = self.config
        name = c.get("name", "?")
        def sla_exceeded(stage):
            started = self._reply_started.get(name)
            if not started:
                return False
            elapsed = time.monotonic() - started
            warn_at = self.config.get("reply_sla_warning", 120)
            deadline = self.config.get("reply_sla_deadline", 150)
            if elapsed >= deadline:
                self.log(f"QN-SLA-002：客户[{name}] 已等待 {int(elapsed)} 秒，{stage} 未完成；"
                         "改发夜间人工跟进回执并保持当前会话")
                self._set_status(phase=f"客户{name}响应超时-发送夜间跟进回执")
                return True
            if elapsed >= warn_at:
                self.log(f"QN-SLA-001：客户[{name}] 已等待 {int(elapsed)} 秒，"
                         f"距人工接管阈值剩 {int(deadline - elapsed)} 秒")
            return False
        now = time.time()
        cd = cfgd.get("replied_cooldown", 600)
        cd_left = self.replied.get(name, 0) + cd - now
        in_cooldown = cd_left > 0

        # 夜间无人值守：发送未确认时只能留在当前会话重试，绝不切换到下一位客户。
        # 保留间隔，避免窗口临时卡顿时高频粘贴/发送。
        if name in self._unreplied:
            last_try = self._unreplied_ts.get(name, 0)
            retry_after = float(cfgd.get("send_retry_interval", 15))
            if now - last_try < retry_after:
                self.log(f"QN-SEND-LOCK-003：客户[{name}] 上次发送未确认；保持当前会话，"
                         f"{int(retry_after - (now - last_try))} 秒后自动重试")
                self._set_status(phase=f"客户{name}发送待确认-当前会话自动重试")
                return
            self.log(f"QN-SEND-RETRY-001：客户[{name}] 保持当前会话开始第 N 次自动重试")
            self._unreplied.discard(name)

        # 【弹窗兜底】千牛在「当前会话未回复/有草稿」时切换客户会弹出
        # 「确认仍要关闭会话吗」二次确认框；弹窗会遮罩聊天窗口并抢走焦点，
        # 之后粘贴、点击全部失效。所以任何操作前先查弹窗，有就取消并停手。
        if self._dismiss_modal(rect, tag=f"处理[{name}]前"):
            cur = self._open_chat[0] or name
            self._unreplied.add(cur)
            self._unreplied_ts[cur] = time.time()
            self.log(f"⚠ 检测到关闭会话确认弹窗并已取消；"
                     f"[{cur}]标记为未回复，本轮停止处理，请人工确认")
            return

        # ---- 打开/切换聊天窗口 ----
        open_name, open_ts = self._open_chat
        need_switch = (open_name != name) or (now - open_ts > 600)
        if need_switch:
            # 顺序保护：上一个客户还没回复成功，绝不能切换走——
            # 千牛会弹「当前客户尚未回复」，弹窗抢焦点后输入/发送全废
            if open_name and open_name in self._unreplied:
                blocked_for = now - getattr(self, "_unreplied_ts", {}).get(open_name, now)
                if blocked_for < cfgd.get("unreplied_block_ttl", 600):
                    self.log(f"⚠ 客户[{open_name}]尚未回复成功，已阻止切换到[{name}]"
                             f"（避免触发“当前客户尚未回复”）——请先人工处理 [{open_name}]")
                    self._set_status(phase=f"客户{open_name}未回复成功-已阻止切换，需人工处理")
                    return
                # 未确认发送绝不自动放行。旧逻辑在 600 秒后切换客户，正是
                # 「草稿未发却切走/触发关闭会话弹窗」的根因。
                self.log(f"QN-SEND-LOCK-001：客户[{open_name}] 未确认发送已持续 "
                         f"{int(blocked_for)} 秒，继续锁定；请人工处理草稿后重启监控")
                self._set_status(phase=f"客户{open_name}未确认发送-已永久锁定")
                return
            l, tp, r, b = rect
            ly = c.get("list_y")
            if ly is not None and 0.0 <= float(ly) <= 1.0:
                ay = int(tp + float(ly) * (b - tp))
                click(l + self.COORDS["list_region"][0] + 60, ay)
                time.sleep(1.2)
                # 切换后立刻复查：若千牛因「上一位客户未回复/有草稿」弹出确认框，
                # 说明这次切换本身就是不允许的——取消弹窗、把上一位客户钉成未回复。
                if self._dismiss_modal((l, tp, r, b), tag=f"切换到[{name}]后"):
                    prev = open_name or name
                    self._unreplied.add(prev)
                    self._unreplied_ts[prev] = now
                    self._open_chat = (prev, now)
                    self.log(f"⚠ 切换触发了「关闭会话」确认弹窗，已取消并留在[{prev}]；"
                             f"[{prev}]标记为未回复，需人工回复后才能继续轮转")
                    return
                img = self.capture_win((l, tp, r, b))  # 切换后重新截聊天区
                if img is None:
                    self.log(f"[{name}] 切换后截图失败，本轮跳过")
                    return
            else:
                self.log(f"QN-SWITCH-001：客户[{name}] 缺少有效列表坐标，拒绝切换")
                return
            self._open_chat = (name, now)
        l, tp, r, b = rect

        # ---- 读取聊天区，提取客户侧消息 ----
        chat_abs = self.COORDS.get("chat_region")
        if not chat_abs:
            return
        chat_img = safe_crop(img, chat_abs, self.log, tag=f"chat_region@{name}")
        if chat_img is None:
            self.log(f"[{name}] 聊天区截图区域无效，本轮跳过")
            return
        q = self.vision_read(chat_img) or {}
        # 传入客户昵称过滤标题栏杂音（标题栏=昵称+商品标题，不是聊天消息）
        msgs = customer_messages(q, exclude_substrings=[name, "系统预估"])
        if isinstance(q, dict) and isinstance(q.get("messages"), list):
            sides = []
            for m in q.get("messages", [])[-8:]:
                if isinstance(m, dict):
                    txt = " ".join(str(m.get("text") or "").split())
                    sides.append(f"{m.get('side','?')}:{txt[:24]}")
            self.log(f"[{name}] 视觉消息诊断: " + (" | ".join(sides) if sides else "空"))
        question = latest_unanswered_customer_question(
            q, exclude_substrings=[name, "系统预估"])
        if not question:
            # 列表的“待回复”状态可能比消息流滞后；最后一条若已是店铺消息，
            # 绝不能重新答历史问题。
            self.log(f"[{name}] 最后一条有效会话消息非买家（可能已回复/人工接管），跳过")
            self._set_cooldown(name, 5, "当前截图无客户侧消息，短暂复查")
            return
        msg_cnt = len(msgs)
        self._last_seen_msg[name] = (question, msg_cnt)
        self._reply_started.setdefault(name, time.monotonic())
        # 识别完成后已经拿到问题，后续即使超时也可走夜间跟进回执，不能静默锁死。

        # ---- 冷静期判定：有新消息才放行 ----
        if in_cooldown:
            prev = self._last_sent_msg.get(name)
            if prev and question == prev[0] and msg_cnt <= prev[1]:
                self.log(f"[{name}] 仍在冷静期（剩 {int(cd_left)} 秒），未检测到新消息，跳过")
                return
            # 客户发了新消息（内容不同，或同名消息条数变多）→ 解除冷静期
            self._reset_cooldown(name, "检测到客户发送了新消息")

        self.log(f"[{name}] 问题: {question[:60]}")
        with self._lock:
            self.stats["handled"] += 1

        reply, mode = self.gen_reply(question)
        if sla_exceeded("生成回复"):
            reply = str(cfgd.get("handoff_reply") or
                        "您好，您的问题我已记录，人工客服上班后会优先为您跟进并回复，感谢您的理解。")
            mode = "handoff_sla"
        if mode == "transfer":
            with self._lock:
                self.stats["transferred"] += 1
            reply = str(cfgd.get("handoff_reply") or
                        "您好，您的问题我已记录，人工客服上班后会优先为您跟进并回复，感谢您的理解。")
            mode = "handoff"
            self.log(f"[{name}] 知识库/模型未能可靠作答，发送夜间人工跟进回执")
        self.log(f"[{name}] 回复({mode}): {reply[:60]}")

        if cfgd.get("auto_pause"):
            self.log(f"[{name}] 已一键暂停，跳过发送")
            return
        if cfgd.get("dry_run", True):
            with self._lock:
                self.stats["dry_run"] += 1
            self.log(f"[{name}] DRY_RUN=干跑，不发送")
            self._last_sent_msg[name] = (question, msg_cnt)
            self._set_cooldown(name, cd, "干跑完成")
            return

        # ---- 发送：必须成功，才允许之后切换其他客户 ----
        self._hold_capture_surface()
        try:
            ok = self.send_reply(rect, reply)
        finally:
            self._release_capture_surface()
        if ok:
            with self._lock:
                self.stats["auto_replied"] += 1
            self._unreplied.discard(name)
            self._last_sent_msg[name] = (question, msg_cnt)
            self._set_cooldown(name, cd, "回复发送成功")
            self._reply_started.pop(name, None)
        else:
            # 发送失败：标记未回复（阻止后续切换），给短冷却并靠新消息复查重试
            self._unreplied.add(name)
            self._unreplied_ts[name] = time.time()
            self._last_sent_msg[name] = (question, msg_cnt)
            self._set_cooldown(name, 0, "发送失败-未回复成功，已阻止切换并留在当前会话自动重试")
        self._audit(name, question, reply, mode, ok)
