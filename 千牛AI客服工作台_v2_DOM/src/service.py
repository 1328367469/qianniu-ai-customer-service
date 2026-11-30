"""千牛自动客服运行时：串行、方向安全、发送未确认不切换。"""
import json
import threading
import time
import re
from difflib import SequenceMatcher
from pathlib import Path
from .engine import Engine
from .history import digest_history
from .models import ReplyJob, ChatMessage
from .customer_profile import CustomerProfileStore
from .product_link import extract_product_urls, read_product_link, read_product_link_browser


class QNService:
    def __init__(self, adapter, faq, config=None, log=None, model=None, erp=None):
        self.adapter = adapter
        self.config = config or {}
        self.log = log or print
        self.engine = Engine(adapter, faq, model=model, config=self.config, log=self.log)
        self.erp = erp
        self.profiles = CustomerProfileStore(self.config.get("profile_store", "logs/customer_profiles.json"))
        self.guard_path = Path(self.config.get("reply_guard", "logs/reply_idempotency.json"))
        # Production config keeps the guard across restarts; unit/in-process
        # callers can leave it off so an old local runtime log cannot affect a
        # fresh test session.
        persist_guard = str(self.config.get("persist_guard_across_restart", False)).lower() in ("1", "true", "yes", "on")
        if persist_guard:
            try:
                self.reply_guard = json.loads(self.guard_path.read_text(encoding="utf-8"))
            except Exception:
                self.reply_guard = {}
        else:
            self.reply_guard = {}
        self.stop_event = threading.Event()
        self.seen = {}
        self._last_history_error = {}
        self.audit_path = Path(self.config.get("audit_log", "logs/v2_audit.jsonl"))
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)

    def _audit(self, item):
        item = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), **item}
        with self.audit_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

    @staticmethod
    def _question_key(text):
        text = re.sub(r"https?://\S+", "", text or "", flags=re.I)
        text = re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE).lower()
        return text[:240]

    def _is_duplicate_question(self, customer_id, question):
        key = self._question_key(question)
        item = self.reply_guard.get(customer_id)
        if not item or not key:
            return False
        age = time.time() - float(item.get("ts", 0))
        cooldown = float(self.config.get("repeat_suppression_seconds", 180))
        if age > cooldown:
            return False
        old = item.get("key", "")
        return key == old or SequenceMatcher(None, key, old).ratio() >= 0.90

    def _remember_question(self, customer_id, question, status):
        self.reply_guard[customer_id] = {
            "key": self._question_key(question), "ts": time.time(), "status": status
        }
        if str(self.config.get("persist_guard_across_restart", False)).lower() in ("1", "true", "yes", "on"):
            self.guard_path.parent.mkdir(parents=True, exist_ok=True)
            self.guard_path.write_text(json.dumps(self.reply_guard, ensure_ascii=False, indent=2), encoding="utf-8")

    def process_history(self, customer_id, messages):
        digest = digest_history(messages, int(self.config.get("max_context_messages", 10)))
        signature = "|".join(f"{m.side}:{m.text}" for m in digest.messages)
        # 同一份历史每秒都会被轮询到；先做签名去重，避免反复输出
        # HISTORY-SKIP，并避免每轮重复执行同一套“已回答”判定。
        if self.seen.get(customer_id) == signature:
            return False
        if not digest.should_reply:
            self.log(f"[{customer_id}] HISTORY-SKIP 最近买家问题已被有效回答")
            self._audit({"customer_id": customer_id, "status": "skip", "reason": "buyer_question_resolved"})
            self.seen[customer_id] = signature
            return False
        if self._is_duplicate_question(customer_id, digest.latest_buyer_question):
            self.log(f"[{customer_id}] IDEMPOTENCY-SKIP 同一问题冷却中，禁止重复发送")
            self._audit({"customer_id": customer_id, "question": digest.latest_buyer_question,
                         "status": "skip", "reason": "duplicate_question_cooldown"})
            self.seen[customer_id] = signature
            return False
        self.seen[customer_id] = signature
        profile = self.profiles.update(customer_id, digest.latest_buyer_question)
        enriched = list(digest.messages)
        enriched.append(ChatMessage("profile", customer_id, "system", "客户画像：" + self.profiles.summary(customer_id)))
        # Read product links only when the buyer actually sends one.
        # 商品链接可能在上一条买家消息中发送，不能只扫描最后一句“这个有货吗”。
        link_urls = []
        for msg in digest.messages:
            if msg.side == "customer":
                for url in extract_product_urls(msg.text):
                    if url not in link_urls:
                        link_urls.append(url)
        for url in link_urls[-3:]:
            meta = None
            if str(self.config.get("product_browser_enabled", True)).lower() in ("1", "true", "yes", "on"):
                meta = read_product_link_browser(
                    url, self.config.get("product_link_timeout_seconds", 2.5),
                    self.config.get("profile_dir", ""),
                    self.config.get("product_catalog", "data/product_catalog.json"))
            if not meta or not meta.get("ok"):
                meta = read_product_link(url, self.config.get("product_link_timeout_seconds", 2.5),
                                         self.config.get("product_catalog", "data/product_catalog.json"))
            if meta.get("ok"):
                enriched.append(ChatMessage("product", customer_id, "system", "商品链接信息：" + json.dumps(meta, ensure_ascii=False)))
                self.log(f"[{customer_id}] PRODUCT-LINK 识别成功")
            else:
                # Do not expose technical failure; let the model ask for the
                # model number/screenshot in a helpful way.
                enriched.append(ChatMessage("product", customer_id, "system", "商品链接已识别，但详情页暂时无法读取，请根据客户问题礼貌索要商品型号或截图。"))
                self.log(f"[{customer_id}] PRODUCT-LINK-001 页面不可读，转为补充信息策略")
        # OCR 有时会把链接截断，但仍能识别出商品标题/价格。用本地目录
        # 反查标题，补齐型号和参数，避免模型误以为“完全没有商品信息”。
        if not any(getattr(m, "message_id", "") == "product" for m in enriched):
            try:
                catalog = json.loads(Path(self.config.get("product_catalog", "data/product_catalog.json")).read_text(encoding="utf-8"))
                question_text = " ".join(m.text for m in digest.messages if m.side == "customer")
                for item_id, info in catalog.items():
                    title = str(info.get("title", "")).strip()
                    if title and any(part in question_text for part in (title, title[:8])):
                        meta = {"item_id": item_id, **info, "source": "catalog_title_match"}
                        enriched.append(ChatMessage("product", customer_id, "system", "商品信息补全：" + json.dumps(meta, ensure_ascii=False)))
                        self.log(f"[{customer_id}] PRODUCT-LINK 通过标题补全商品参数")
                        break
            except Exception:
                pass
        # ERP is queried only for intents that need fresh transaction data.
        erp_on = str(self.config.get("erp_enabled", False)).lower() in ("1", "true", "yes", "on")
        if self.erp and erp_on:
            q = digest.latest_buyer_question
            if any(w in q for w in ("订单", "物流单号", "售后", "退款", "发票", "购买记录", "库存", "有货", "剩余", "多少")):
                try:
                    product_id = ""
                    for m in enriched:
                        if getattr(m, "message_id", "") == "product":
                            try:
                                product_id = json.loads(m.text.replace("商品链接信息：", "", 1)).get("item_id", "")
                            except Exception:
                                pass
                    # customer_id 在千牛侧就是买家旺旺昵称；ERP 主键始终使用昵称。
                    data = self.erp.lookup(nickname=customer_id, product_id=product_id)
                    enriched.append(ChatMessage("erp", customer_id, "system", "ERP查询结果：" + json.dumps(data, ensure_ascii=False)))
                    self.log(f"[{customer_id}] ERP-LOOKUP 成功")
                except Exception as exc:
                    self.log(f"[{customer_id}] ERP-LOOKUP-001 查询失败，继续使用FAQ/兜底: {exc}")
        job = ReplyJob(customer_id, digest.latest_buyer_question, enriched)
        ok = self.engine.handle(job)
        self._remember_question(customer_id, job.question, job.state.value)
        self._audit({"customer_id": customer_id, "question": job.question,
                     "reply": job.reply, "status": job.state.value,
                     "error_code": job.error_code, "elapsed": round(job.elapsed, 3)})
        return ok

    def run_once(self, history_reader):
        """One bounded polling cycle. history_reader must return structured messages."""
        customer = self.adapter.current_customer()
        if not customer:
            return False
        try:
            messages = history_reader(customer)
        except Exception as exc:
            code = str(exc).split(":", 1)[0]
            now = time.time()
            if now - self._last_history_error.get(code, 0) >= 10:
                self.log(f"[UIA-HISTORY-001] {exc}")
                self._last_history_error[code] = now
            return False
        return self.process_history(customer, messages)

    def run_forever(self, history_reader):
        interval = float(self.config.get("poll_interval_seconds", 1))
        while not self.stop_event.is_set():
            try:
                self.run_once(history_reader)
            except Exception as exc:
                self.log(f"[QN-RUNTIME-001] {exc}")
                try:
                    self.adapter.refresh()
                except Exception:
                    pass
            self.stop_event.wait(interval)

    def stop(self):
        self.stop_event.set()
