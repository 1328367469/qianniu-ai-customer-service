"""Small local customer-profile store used to enrich model context."""
import json
import time
from pathlib import Path


class CustomerProfileStore:
    def __init__(self, path="logs/customer_profiles.json"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.data = {}

    def update(self, customer_id, question):
        p = self.data.setdefault(customer_id, {"customer_id": customer_id, "intents": [], "tags": []})
        p["last_question"] = question
        p["message_count"] = int(p.get("message_count", 0)) + 1
        p["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        for intent, words in {
            "产品咨询": "产品型号参数规格接口电压电流",
            "库存发货": "库存现货缺货发货快递物流到货",
            "价格采购": "价格优惠批量采购定制",
            "售后服务": "售后退货换货维修质保发票",
            "技术排错": "报错故障不转发热噪音抖动安装",
        }.items():
            if any(w in question for w in words) and intent not in p["intents"]:
                p["intents"].append(intent)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def summary(self, customer_id):
        p = self.data.get(customer_id, {})
        return json.dumps({k: p.get(k) for k in ("customer_id", "intents", "tags", "last_question", "message_count") if k in p}, ensure_ascii=False)
