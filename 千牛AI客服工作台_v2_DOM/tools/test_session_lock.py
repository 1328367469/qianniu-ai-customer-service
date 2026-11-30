# -*- coding: utf-8 -*-
"""会话锁回归：发送未确认时绝不自动放行；只能人工确认解除。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

from monitor import MonitorEngine

engine = MonitorEngine.__new__(MonitorEngine)
engine._unreplied = {"测试买家"}
engine._unreplied_ts = {"测试买家": 1.0}
engine._last_seen_msg = {"测试买家": ("请问有货吗", 1)}
engine._last_sent_msg = {}
engine._reply_started = {"测试买家": 1.0}
engine.replied = {}
engine._open_chat = ("测试买家", 1.0)
engine.config = {"replied_cooldown": 600}
engine.log = lambda message: print(message)
engine._set_status = lambda **kw: print("status", kw)

names = engine.clear_manual_locks()
assert names == ["测试买家"], names
assert not engine._unreplied
assert engine._last_sent_msg["测试买家"] == ("请问有货吗", 1)
assert "测试买家" in engine.replied
assert engine._open_chat == (None, 0.0)
print("PASS | 发送失败锁只能由人工确认解除，且旧消息进入冷静期不重复回复")
