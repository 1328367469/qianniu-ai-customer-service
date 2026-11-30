"""Generic read-only ERP customer/order lookup adapter.

It intentionally performs no writes. Each ERP vendor can be integrated by
mapping its response fields to the small normalized structure returned here.
"""
import requests
import re


class ERPClient:
    def __init__(self, base_url="", token="", timeout=3, lookup_path="/customer/lookup",
                 customer_param="nickname"):
        self.base_url = (base_url or "").rstrip("/")
        self.token = token or ""
        self.timeout = float(timeout)
        self.lookup_path = lookup_path or "/customer/lookup"
        # 旺旺昵称是 ERP 的主关联键；可按具体 ERP 文档改成 nick/user_name 等。
        self.customer_param = customer_param or "nickname"

    @staticmethod
    def _mask_phone(value):
        s = str(value or "")
        return re.sub(r"(\d{3})\d{4}(\d{2,4})", r"\1****\2", s)

    @staticmethod
    def _mask_address(value):
        s = str(value or "")
        return s[:6] + "****" if len(s) > 6 else s

    def lookup(self, nickname, order_id="", product_id=""):
        if not self.base_url:
            return {}
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        # 不以商品 ID 作为客户查询主键。商品 ID 只用于库存/商品过滤。
        params = {self.customer_param: nickname}
        if order_id:
            params["order_id"] = order_id
        if product_id:
            params["product_id"] = product_id
        r = requests.get(self.base_url + self.lookup_path, params=params,
                         headers=headers, timeout=self.timeout)
        if not r.ok:
            raise RuntimeError(f"ERP_HTTP_{r.status_code}: {r.text[:200]}")
        data = r.json()
        phone = data.get("phone") or data.get("mobile") or data.get("contact_phone", "")
        address = data.get("shipping_address") or data.get("address") or ""
        return {
            "customer_id": data.get("customer_id") or data.get("nickname") or nickname,
            "nickname": data.get("nickname") or nickname,
            "customer_name": data.get("customer_name") or data.get("name", ""),
            "order_no": data.get("order_no") or data.get("order_id", ""),
            "orders": data.get("orders", []),
            "purchase_history": data.get("purchase_history") or data.get("purchases", []),
            "after_sales": data.get("after_sales", []),
            "shipping_address": self._mask_address(address),
            "phone": self._mask_phone(phone),
            "inventory": data.get("inventory") or data.get("stock") or {},
            "tags": data.get("tags", []),
        }
