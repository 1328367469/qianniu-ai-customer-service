"""千牛网页端首轮可行性探针。

探针只读取页面状态，不自动输入账号密码，也不发送消息。
登录后运行：python tools/web_probe.py
"""
import asyncio
import json
from pathlib import Path


async def main():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("WEB-PROBE-ENV-001: 请先安装 requirements-v2.txt")
        return 2
    cfg = json.loads((Path(__file__).parents[1] / "data" / "v2_config.json").read_text(encoding="utf-8"))
    async with async_playwright() as p:
        browser = await p.chromium.launch_persistent_context(
            cfg["profile_dir"], headless=False, args=["--start-maximized"])
        page = await browser.new_page()
        await page.goto(cfg["browser_url"], wait_until="domcontentloaded")
        print("URL:", page.url)
        print("TITLE:", await page.title())
        print("LOGIN_HINT:", "登录" in (await page.locator("body").inner_text())[:4000])
        print("INPUTS:", await page.locator("input,textarea,[contenteditable='true']").count())
        print("BUTTONS:", await page.locator("button").count())
        print("PROBE_DONE: 需根据实际 DOM 填写 selectors 后再进入自动发送")
        await browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
