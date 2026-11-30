"""淘宝/天猫商品链接识别与轻量元数据读取。"""
import re
import html
import requests
import json
import os
from pathlib import Path
from urllib.parse import urlparse, unquote

URL_RE = re.compile(r"https?://[^\s<>\u3001\u3002\uff0c\uff01\uff1f\uff1b]+", re.I)
ALLOWED_HOSTS = {"taobao.com", "www.taobao.com", "item.taobao.com", "tmall.com", "detail.tmall.com",
                 "h5.m.taobao.com", "m.tb.cn", "e.tb.cn", "s.tb.cn", "uland.taobao.com"}


def read_product_link_browser(url, timeout=2.5, profile_dir="", catalog_path="data/product_catalog.json"):
    """读取渲染后的商品页；浏览器依赖或页面失败时返回 None，交给后备解析。"""
    host = (urlparse(url).hostname or "").lower()
    if not (host in ALLOWED_HOSTS or host.endswith(".taobao.com") or host.endswith(".tmall.com")):
        return None
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            args = {"headless": True}
            chrome_candidates = [
                os.environ.get("QN_CHROME_PATH", ""),
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            ]
            chrome_path = next((x for x in chrome_candidates if x and os.path.exists(x)), "")
            if chrome_path:
                args["executable_path"] = chrome_path
            if profile_dir:
                args["user_data_dir"] = profile_dir
            browser = p.chromium.launch_persistent_context(**args)
            page = browser.pages[0] if browser.pages else browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=max(500, int(float(timeout) * 1000)))
            page.wait_for_timeout(min(700, max(100, int(float(timeout) * 250))))
            title = (page.title() or "").strip()
            body = page.locator("body").inner_text(timeout=800)[:12000]
            final_url = page.url
            item_id = ""
            for candidate in (final_url, page.content()[:300000]):
                match = re.search(r"[?&](?:id|itemId|item_id)[=\\\":](\\d+)", candidate or "", re.I)
                if match:
                    item_id = match.group(1)
                    break
            price = ""
            match = re.search(r"(?:¥|￥|价格|售价)\\s*([0-9]+(?:\\.[0-9]{1,2})?)", body)
            if match:
                price = match.group(1)
            # 浏览器拿到的是实时页面数据，本地目录补充稳定的型号/参数。
            catalog = {}
            try:
                catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
            except Exception:
                pass
            known = catalog.get(item_id, {}) if item_id else {}
            browser.close()
            if title or item_id:
                return {"url": url, "final_url": final_url, "item_id": item_id,
                        "title": title[:300] or known.get("title", ""), "price": price,
                        "category": known.get("category", ""),
                        "parameters": known.get("parameters", {}), "page_text": body,
                        "ok": True, "source": "browser_dom"}
    except Exception:
        return None
    return None


def extract_product_urls(text):
    result = []
    for raw in URL_RE.findall(text or ""):
        url = raw.rstrip("，。！？；,.;!?")
        host = (urlparse(url).hostname or "").lower()
        if host in ALLOWED_HOSTS or host.endswith(".taobao.com") or host.endswith(".tmall.com"):
            if url not in result:
                result.append(url)
    return result[:3]


def read_product_link(url, timeout=2.5, catalog_path="data/product_catalog.json"):
    """Return safe, best-effort metadata; never raises to the reply loop."""
    # 先从原始链接提取商品号并查本地目录。短链/详情页可能被登录态、风控
    # 或网络策略拦截，但商品号本身仍足以定位已配置的商品，不能直接判定为“打不开”。
    catalog = {}
    try:
        catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    except Exception:
        pass
    early_id = ""
    for pattern in (r"[?&](?:id|itemId|item_id)=(\d+)", r"/(?:item/|i)(\d{6,})"):
        m_early = re.search(pattern, url or "", re.I)
        if m_early:
            early_id = m_early.group(1)
            break
    early_known = catalog.get(early_id, {}) if early_id else {}
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=True)
        text = r.text[:800_000]
        # 淘宝分享短链通常返回一个中转 HTML，其中的 JS 变量包含真实
        # item.taobao.com 地址；解析它比依赖浏览器跳转更稳定。
        target = ""
        m_target = re.search(r"(?:var\s+url|url)\s*=\s*['\"](https?://[^'\"]+)", text, re.I)
        if m_target and "item.taobao.com" in m_target.group(1):
            target = html.unescape(m_target.group(1)).replace("\\/", "/")
        title = ""
        m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
        if m:
            title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
        if not title:
            m = re.search(r'property=["\']og:title["\'][^>]*content=["\']([^"\']+)', text, re.I)
            title = html.unescape(m.group(1)).strip() if m else ""
        item_id = ""
        for candidate in (target, r.url, url):
            m_id = re.search(r"[?&]id=(\d+)", candidate or "", re.I)
            if m_id:
                item_id = m_id.group(1)
                break
        if target and target != r.url:
            try:
                rr = requests.get(target, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
                tm = re.search(r"<title[^>]*>(.*?)</title>", rr.text[:800_000], re.I | re.S)
                if tm:
                    title = html.unescape(re.sub(r"\s+", " ", tm.group(1))).strip()
            except Exception:
                pass
        known = catalog.get(item_id, {}) if item_id else {}
        title = title or known.get("title", "")
        return {"url": url, "final_url": target or r.url, "item_id": item_id,
                "title": title[:300], "category": known.get("category", ""),
                "parameters": known.get("parameters", {}), "status": r.status_code,
                "ok": bool(title or item_id)}
    except Exception as exc:
        if early_id and early_known:
            return {"url": url, "final_url": url, "item_id": early_id,
                    "title": early_known.get("title", ""),
                    "category": early_known.get("category", ""),
                    "parameters": early_known.get("parameters", {}),
                    "status": 0, "ok": True, "source": "local_catalog",
                    "warning": "页面未访问成功，已使用本地商品目录"}
        return {"url": url, "ok": False, "reason": type(exc).__name__}
