"""千牛 AI 客服工作台 · 入口（单实例 + 二次启动唤回）。"""
import ctypes
import tkinter as tk

import win32gui
import win32con

from gui import WorkbenchApp

TITLE = "千牛AI客服工作台"
MUTEX_NAME = "Global\\QianNiuAIWorkbench_SingleInstance_v1"
_mutex_handle = None


def _find_workbench_window():
    """复用 monitor 的实现：必须排除千牛自带的「千牛工作台」窗口。"""
    try:
        from monitor import find_workbench_hwnd
        return find_workbench_hwnd()
    except Exception:
        return None


def _wake_existing_instance():
    """若已有实例在运行：唤回它的窗口并返回 True（本进程随即退出）。

    为什么需要：工作台支持「隐藏到后台」——隐藏后任务栏也看不到，
    没有唤回手段就再也找不回来了。有了这个机制，用户想看日志时
    直接再双击一次 exe 即可，无需托盘图标 / 全局热键等额外依赖。
    """
    # 不用互斥体（跨进程错误码在打包环境不够稳），改为查窗口是否存在：
    # EnumWindows 能枚举到已隐藏的顶层窗口，找到就说明已有实例在跑。
    h = _find_workbench_window()
    if not h:
        return False
    if h:
        try:
            if win32gui.IsIconic(h):
                win32gui.ShowWindow(h, win32con.SW_RESTORE)
            try:
                win32gui.ShowWindow(h, win32con.SW_SHOW)
            except Exception:
                pass
            win32gui.SetForegroundWindow(h)
        except Exception:
            pass
    return True


def main():
    if _wake_existing_instance():
        return
    root = tk.Tk()
    root.title(TITLE)
    root.geometry("1020x680")
    root.minsize(880, 560)
    WorkbenchApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
