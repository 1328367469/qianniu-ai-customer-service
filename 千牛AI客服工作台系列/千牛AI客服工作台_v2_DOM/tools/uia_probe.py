"""只读探针：输出千牛 UIA 控件信息，不输入、不点击、不发送。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from src.uia_adapter import QNUIAAdapter


def main():
    a = QNUIAAdapter()
    a.refresh()
    edit = a.composer()
    btn = a.send_button()
    print("UIA_WINDOW=OK")
    print("CUSTOMER=", a.current_customer())
    print("COMPOSER=", edit.Exists(1), edit.ControlTypeName, edit.AutomationId)
    print("COMPOSER_VALUE=", repr(a.read_composer()))
    print("SEND_BUTTON=", btn.Exists(1), btn.IsEnabled, btn.AutomationId)
    print("PROBE_DONE")


if __name__ == "__main__":
    main()
