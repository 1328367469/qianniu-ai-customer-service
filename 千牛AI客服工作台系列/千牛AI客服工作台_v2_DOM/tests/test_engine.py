import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))

from src.engine import Engine
from src.models import ReplyJob, SessionState
from src.faq import FAQStore


class Adapter:
    def __init__(self):
        self.typed = ""
        self.clicked = False

    def fill_composer(self, text):
        self.typed = text
        return self.typed == text

    def click_send(self):
        self.clicked = True
        return True

    def verify_sent(self, text, timeout):
        return self.clicked and self.typed == text


def test_closed_loop():
    a = Adapter()
    e = Engine(a, FAQStore([{"question": "库存", "answer": "现货充足", "keywords": ["库存"]}]), config={})
    job = ReplyJob("buyer-1", "当前库存？")
    assert e.handle(job) is True
    assert job.state == SessionState.SENT
    assert a.typed == "现货充足"


def test_failed_send_keeps_lock():
    class Bad(Adapter):
        def verify_sent(self, text, timeout):
            return False
    a = Bad()
    e = Engine(a, FAQStore([{"question": "库存", "answer": "现货", "keywords": ["库存"]}]), config={})
    job = ReplyJob("buyer-2", "库存")
    assert e.handle(job) is False
    assert job.state == SessionState.FAILED_LOCKED
    assert e.locked_customer == "buyer-2"


def test_duplicate_warning_auto_recovery():
    class Warn(Adapter):
        def __init__(self):
            super().__init__(); self.last_error_code = ""; self.n = 0
        def click_send(self):
            self.n += 1
            if self.n == 1:
                self.last_error_code = "QN-DUPLICATE-WARN"
                return False
            return True
        def dismiss_duplicate_warning(self): return True
        def verify_sent(self, text, timeout): return self.n == 2
    a = Warn()
    e = Engine(a, FAQStore([{"question": "库存", "answer": "现货", "keywords": ["库存"]}]), config={})
    assert e.handle(ReplyJob("buyer-3", "库存")) is True


def test_model_empty_still_sends_safe_reply():
    a = Adapter()
    e = Engine(a, FAQStore([]), model=lambda *args: "", config={})
    assert e.handle(ReplyJob("buyer-4", "复杂问题")) is True
    assert a.typed
    assert "已收到" in a.typed


def test_model_exception_still_sends_safe_reply():
    a = Adapter()
    def broken(*args):
        raise TimeoutError("model timeout")
    e = Engine(a, FAQStore([]), model=broken, config={})
    assert e.handle(ReplyJob("buyer-5", "复杂问题")) is True
    assert "请您稍候" in a.typed
