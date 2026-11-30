"""客户电脑交付前自检：不依赖分辨率和鼠标坐标。"""
import ctypes
import platform
from .uia_adapter import QNUIAAdapter


def run_preflight(adapter=None):
    a = adapter or QNUIAAdapter()
    root = a.refresh()
    user32 = ctypes.windll.user32
    return {
        "ok": True,
        "os": platform.platform(),
        "uia_window": root.Name,
        "window_handle": a._handle(),
        "customer_control": bool(root.TextControl(AutomationId="UIWindow.centralwidget.SubChatView.ChatDisplayWidget.ChatContentView.titleWidget.titlename").Exists(0)),
        "composer_control": bool(a.composer().Exists(0)),
        "send_control": bool(a.send_button().Exists(0)),
        "dpi_x": user32.GetDpiForWindow(a._handle()) if a._handle() else 0,
        "screen": (user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)),
    }
