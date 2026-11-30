"""受限视觉历史读取器（仅在 UIA 无法取得正文时使用）。"""
import json
import time
import hashlib
from pathlib import Path
from PIL import ImageGrab


class VisionHistoryReader:
    def __init__(self, hwnd, client, capture_dir="logs/captures", timeout=8, activate=None):
        self.hwnd = hwnd
        self.client = client
        self.capture_dir = Path(capture_dir)
        self.capture_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.activate = activate
        self._last_hash = ""
        self._last_messages = []

    def __call__(self, customer_id):
        import win32gui
        if self.activate and not self.activate(self.hwnd):
            raise RuntimeError("VISION-FOREGROUND-001: 千牛未处于前台，拒绝读取和发送")
        if win32gui.GetForegroundWindow() != self.hwnd:
            raise RuntimeError("VISION-FOREGROUND-002: 截图前台校验失败")
        left, top, right, bottom = win32gui.GetWindowRect(self.hwnd)
        # 排除左侧列表、右侧资料栏和底部输入区，只截聊天记录区。
        box = (left + 290, top + 170, right - 600, bottom - 220)
        path = self.capture_dir / f"history_{int(time.time()*1000)}.png"
        ImageGrab.grab(bbox=box).save(path)
        digest = hashlib.sha1(path.read_bytes()).hexdigest()
        if digest == self._last_hash:
            return self._last_messages
        prompt = (
            "你是千牛聊天历史解析器，只读取聊天记录气泡，不读取标题栏、输入框、按钮。"
            f"当前买家ID是“{customer_id}”，店铺身份通常显示为“成都爱控电子:小艾”。"
            "优先依据气泡旁的发送者昵称和消息标题判断方向：出现买家ID为customer，出现店铺身份为shop；"
            "左右位置和颜色只能作为辅助，左侧白色通常是customer，右侧彩色通常是shop，灰色系统消息是system。"
            "按时间顺序返回严格JSON：{\"messages\":[{\"side\":\"customer|shop|system|unknown\",\"text\":\"原文\",\"timestamp\":\"\"}]}。"
            "无法从昵称、标题或位置确认方向的消息必须标为unknown，不要猜。"
        )
        raw = self.client.analyze(str(path), prompt)
        if isinstance(raw, dict):
            return raw.get("messages", [])
        try:
            data = json.loads(raw)
        except Exception:
            from app.vision_client import parse_json_text
            data = parse_json_text(raw)
        messages = data.get("messages", []) if isinstance(data, dict) else []
        self._last_hash = digest
        self._last_messages = messages
        return messages
