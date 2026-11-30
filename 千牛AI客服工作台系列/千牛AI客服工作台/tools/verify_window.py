"""验证打包后台窗口的实际位置。

用法：python verify_window.py <exe路径>
启动 exe -> 等 6 秒 -> 读取标题含「千牛AI客服工作台」的窗口矩形 -> 结束进程。
"""
import os
import sys
import time
import subprocess
import win32gui
import ctypes

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

exe = sys.argv[1]
if not os.path.exists(exe):
    print("EXE_NOT_FOUND", exe)
    sys.exit(1)

p = subprocess.Popen([exe], cwd=os.path.dirname(exe))
print("PID:", p.pid)

SW = win32api_w = None
import win32api  # noqa
SW = win32api.GetSystemMetrics(0)
SH = win32api.GetSystemMetrics(1)
print(f"屏幕(物理像素): {SW} x {SH}")

found = None
for _ in range(30):
    time.sleep(0.5)
    res = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            t = win32gui.GetWindowText(h)
            if "千牛AI客服工作台" in t:
                res.append((h, t))

    win32gui.EnumWindows(cb, res)
    if res:
        found = res[0]
        break

if not found:
    print("RESULT: 未找到工作台窗口")
else:
    h, t = found
    l, tp, r, b = win32gui.GetWindowRect(h)
    print(f"RESULT: title={t!r} rect=({l},{tp},{r},{b}) w={r-l} h={b-tp}")
    print(f"是否位于右半屏: {l >= SW*0.45}")
    print(f"是否与左半屏重叠: {l < SW*0.5 - 5}")

time.sleep(1)
try:
    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                   capture_output=True)
    print("已结束进程")
except Exception as e:
    print("结束进程失败:", e)
