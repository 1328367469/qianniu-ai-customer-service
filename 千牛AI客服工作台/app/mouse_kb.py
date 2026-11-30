"""可复用键鼠模拟模块（阶段二/三复用）。纯 win32api，不依赖 pyautogui 也能跑。"""
import ctypes
import time
import win32api
import win32con
import win32clipboard
import win32gui


def read_clipboard():
    win32clipboard.OpenClipboard()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
            return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
        return None
    finally:
        win32clipboard.CloseClipboard()


def force_foreground(hwnd):
    """强制把窗口带到前台（ALT 技巧绕过 SetForegroundWindow 限制）。"""
    try:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    except Exception:
        pass
    try:
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)  # ALT down
        win32gui.SetForegroundWindow(hwnd)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
    except Exception:
        pass
    time.sleep(0.3)


def type_unicode(text, per_char_delay=0.01):
    """SendInput KEYEVENTF_UNICODE 直输中文，不依赖剪贴板。需窗口已获得键盘焦点。"""
    PUL = ctypes.POINTER(ctypes.c_ulong)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort),
                    ("wScan", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong),
                    ("dwExtraInfo", PUL)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong),
                    ("ki", KEYBDINPUT),
                    ("padding", ctypes.c_ubyte * 8)]

    KEYEVENTF_UNICODE = 0x0004
    INPUT_KEYBOARD = 1

    def _send(scan, flags):
        inp = INPUT(type=INPUT_KEYBOARD,
                    ki=KEYBDINPUT(0, scan, flags, 0, None))
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    for ch in text:
        code = ord(ch)
        _send(code, KEYEVENTF_UNICODE)
        _send(code, KEYEVENTF_UNICODE | 0x0002)  # KEYEVENTF_KEYUP
        time.sleep(per_char_delay)
    time.sleep(0.2)


def paste_text(text, clear_first=False):
    """中文输入方式一：写剪贴板 + Ctrl+V。返回剪贴板回读内容用于自检。

    clear_first=True 时先 Ctrl+A 全选输入框内容再粘贴（覆盖式写入）。
    为什么需要：人工客服可能留了未发送的草稿，直接 Ctrl+V 会把草稿和机器人
    回复拼成一条发出去。仅在调用方确认已点中输入框、拿到焦点后使用。
    """
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
    finally:
        win32clipboard.CloseClipboard()
    time.sleep(0.15)
    if clear_first:
        keybd(win32con.VK_CONTROL, down=True)
        time.sleep(0.05)
        keybd(ord('A'), down=True); time.sleep(0.05); keybd(ord('A'), down=False)
        time.sleep(0.05)
        keybd(win32con.VK_CONTROL, down=False)
        time.sleep(0.15)
        keybd(win32con.VK_BACK, down=True); time.sleep(0.05); keybd(win32con.VK_BACK, down=False)
        time.sleep(0.15)
    keybd(win32con.VK_CONTROL, down=True)
    time.sleep(0.05)
    keybd(ord('V'), down=True)
    time.sleep(0.05)
    keybd(ord('V'), down=False)
    time.sleep(0.05)
    keybd(win32con.VK_CONTROL, down=False)
    time.sleep(0.2)
    return read_clipboard()


def move(x, y):
    win32api.SetCursorPos((int(x), int(y)))


def click(x, y, delay=0.08):
    move(x, y)
    time.sleep(0.06)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(delay)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.1)


def double_click(x, y):
    click(x, y)
    time.sleep(0.06)
    click(x, y)


def scroll(dy, x=None, y=None):
    """dy>0 向上滚，dy<0 向下滚（毫秒级、在指定点滚动）。"""
    if x is not None and y is not None:
        move(x, y)
        time.sleep(0.15)
    win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, int(dy), 0)
    time.sleep(0.3)


def copy_to_clipboard(text):
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
    finally:
        win32clipboard.CloseClipboard()


def keybd(vk, down=True):
    flag = 0 if down else win32con.KEYEVENTF_KEYUP
    win32api.keybd_event(vk, 0, flag, 0)


def press_enter():
    keybd(win32con.VK_RETURN, True)
    time.sleep(0.05)
    keybd(win32con.VK_RETURN, False)
    time.sleep(0.2)


def press_ctrl_enter():
    """Ctrl+Enter 发送（千牛设置里把发送键改成了 Ctrl+Enter 时用）。"""
    keybd(win32con.VK_CONTROL, True)
    time.sleep(0.05)
    keybd(win32con.VK_RETURN, True)
    time.sleep(0.05)
    keybd(win32con.VK_RETURN, False)
    time.sleep(0.05)
    keybd(win32con.VK_CONTROL, False)
    time.sleep(0.2)
