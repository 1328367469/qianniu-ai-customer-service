"""千牛桌面客户端 UI Automation 适配器。

千牛窗口是 Qt/Cef，但讲述人模式暴露了稳定的 AutomationId，
因此优先使用 UIA，不再依赖 DPI/屏幕坐标。
"""
import time
import ctypes
import uiautomation as auto
import win32gui
import win32api
import win32con


ROOT_TITLE = "成都爱控电子:小艾-接待中心"
INPUT_ID = "UIWindow.centralwidget.SubChatView.ChatDisplayWidget.ChatContentView.splitter.sendMsgWidget.chatInputArea.plainTextEdit"
SEND_ID = "UIWindow.centralwidget.SubChatView.ChatDisplayWidget.ChatContentView.splitter.sendMsgWidget.enterAreaKeyWidget.sendMsg"
TITLE_ID = "UIWindow.centralwidget.SubChatView.ChatDisplayWidget.ChatContentView.titleWidget.titlename"


def find_reception(title=ROOT_TITLE):
    """Find the visible QN ChatView without a slow UIA tree scan.

    QN changes the top-level caption between ``千牛工作台`` and the shop
    reception caption.  Enumerating native top-level HWNDs is both faster and
    more reliable than asking UIA to search every desktop child.
    """
    found = []
    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        caption = win32gui.GetWindowText(hwnd) or ""
        cls = win32gui.GetClassName(hwnd) or ""
        # 不能用“标题包含千牛”：可视化工作台自身也含有“千牛”字样。
        # 千牛接待窗口稳定特征是 Qt 的 ChatView 类，标题只作兼容兜底。
        if cls == "ChatView" or caption == title:
            found.append(hwnd)
    win32gui.EnumWindows(cb, None)
    for hwnd in found:
        try:
            c = auto.ControlFromHandle(hwnd)
            if c.Exists(0) and (c.ClassName == "ChatView" or c.Name == title):
                return c
        except Exception:
            continue
    raise RuntimeError("UIA-WINDOW-001: 未找到可见千牛接待窗口")


class QNUIAAdapter:
    def __init__(self, title=ROOT_TITLE):
        self.title = title
        self.root = None
        self.last_error_code = ""

    def refresh(self):
        self.root = find_reception(self.title)
        if not self.root.Exists(1):
            raise RuntimeError("UIA-WINDOW-001: 未找到千牛接待中心")
        return self.root

    def _root(self):
        return self.root if self.root and self.root.Exists(0) else self.refresh()

    def _handle(self):
        root = self._root()
        return int(getattr(root, "Handle", 0) or getattr(root, "NativeWindowHandle", 0) or 0)

    def _activate_window(self, hwnd):
        """Bring QN to foreground even when Codex/another window owns focus."""
        if not hwnd:
            return False
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        fg = win32gui.GetForegroundWindow()
        current = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, 0) if fg else 0
        qn_tid = user32.GetWindowThreadProcessId(hwnd, 0)
        attached = []
        try:
            for tid in (fg_tid, qn_tid):
                if tid and tid != current:
                    user32.AttachThreadInput(tid, current, True)
                    attached.append(tid)
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.15)
            return win32gui.GetForegroundWindow() == hwnd
        finally:
            for tid in reversed(attached):
                user32.AttachThreadInput(tid, current, False)

    def duplicate_warning(self):
        """Return the QN anti-repeat warning window, if currently visible."""
        found = []
        def cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and "服务态度提醒" in (win32gui.GetWindowText(hwnd) or ""):
                found.append(hwnd)
        win32gui.EnumWindows(cb, None)
        for hwnd in found:
            try:
                c = auto.ControlFromHandle(hwnd)
                info = c.TextControl(searchDepth=10, AutomationId="UIWindow.centralwidget.SubChatView.ChatDisplayWidget.ChatContentView.InterventionReceptionView.widget_main.widget_msg.labInfo")
                if info.Exists(0):
                    return info.Name or "重复消息风控弹窗"
            except Exception:
                pass
        return ""

    def dismiss_duplicate_warning(self):
        """Close the anti-repeat dialog via its safe “返回修改” action."""
        found = []
        def cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and "服务态度提醒" in (win32gui.GetWindowText(hwnd) or ""):
                found.append(hwnd)
        win32gui.EnumWindows(cb, None)
        for hwnd in found:
            try:
                c = auto.ControlFromHandle(hwnd)
                b = c.ButtonControl(searchDepth=10, AutomationId="UIWindow.centralwidget.SubChatView.ChatDisplayWidget.ChatContentView.InterventionReceptionView.widget_main.widget_btn.okPushButton")
                if b.Exists(0):
                    b.Click()
                    time.sleep(0.3)
                    return not self.duplicate_warning()
            except Exception:
                pass
        return False

    def fast_status(self):
        """Read only direct controls; intended for the <2s polling loop."""
        root = self._root()
        edit = root.EditControl(AutomationId=INPUT_ID)
        btn = root.ButtonControl(AutomationId=SEND_ID)
        return {
            "customer": self.current_customer(),
            "composer": self.read_composer(),
            "composer_exists": bool(edit.Exists(0)),
            "send_enabled": bool(btn.Exists(0) and btn.IsEnabled),
        }

    def current_customer(self):
        c = self._root().TextControl(AutomationId=TITLE_ID)
        return (c.Name or "").strip() if c.Exists(1) else ""

    def composer(self):
        return self._root().EditControl(AutomationId=INPUT_ID)

    def send_button(self):
        return self._root().ButtonControl(AutomationId=SEND_ID)

    def read_composer(self):
        edit = self.composer()
        if not edit.Exists(1):
            return ""
        try:
            return (edit.GetValuePattern().Value or "").strip()
        except Exception:
            return (edit.GetLegacyIAccessiblePattern().Value or "").strip()

    def fill_composer(self, text):
        edit = self.composer()
        if not edit.Exists(1):
            return False
        edit.SetFocus()
        try:
            edit.GetValuePattern().SetValue(text)
        except Exception:
            # Qt 富文本控件的 UIA ValuePattern 在部分版本只读，
            # 这里保留剪贴板输入作为第二层，但仍用 UIA 回读校验。
            import win32clipboard
            import win32con
            import win32api
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()
            win32api.keybd_event(win32con.VK_CONTROL, 0, 0, 0)
            win32api.keybd_event(ord("A"), 0, 0, 0)
            win32api.keybd_event(ord("A"), 0, win32con.KEYEVENTF_KEYUP, 0)
            win32api.keybd_event(ord("V"), 0, 0, 0)
            win32api.keybd_event(ord("V"), 0, win32con.KEYEVENTF_KEYUP, 0)
            win32api.keybd_event(win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.2)
        return self.read_composer() == text.strip()

    def click_send(self):
        self.last_error_code = ""
        btn = self.send_button()
        if not btn.Exists(1) or not btn.IsEnabled:
            return False
        # Qt/Cef 的按钮在后台调用 UIA Click() 时可能只改变控件状态，
        # 不会触发真正的发送。先把千牛窗口置前，再以 UIA 点击为首选。
        try:
            hwnd = self._handle()
            if hwnd:
                if not self._activate_window(hwnd):
                    return False
        except Exception:
            pass
        btn.Click()
        time.sleep(0.25)
        # 发送按钮 Click 未清空输入框时，按千牛当前配置的“Enter 发送”。
        # 这一步只在仍有原文时执行，避免重复发送。
        if self.read_composer():
            try:
                edit = self.composer()
                edit.SetFocus()
                time.sleep(0.05)
                win32api.keybd_event(win32con.VK_RETURN, 0, 0, 0)
                win32api.keybd_event(win32con.VK_RETURN, 0, win32con.KEYEVENTF_KEYUP, 0)
            except Exception:
                return False
        time.sleep(0.3)
        if self.duplicate_warning():
            # Never click “继续发送”; repeated-message protection is a hard stop.
            self.last_error_code = "QN-DUPLICATE-WARN"
            return False
        return True

    def verify_sent(self, reply, timeout=3.0):
        deadline = time.monotonic() + timeout
        empty_since = None
        hwnd = self._handle()
        while time.monotonic() < deadline:
            if self.duplicate_warning():
                return False
            if hwnd and win32gui.GetForegroundWindow() != hwnd:
                return False
            if self.read_composer() == "":
                empty_since = empty_since or time.monotonic()
                # Cef/UIA occasionally reports a transient empty value while
                # the draft is still present; require a stable empty period.
                if time.monotonic() - empty_since >= 0.6:
                    return True
            else:
                empty_since = None
            time.sleep(0.2)
        return False
