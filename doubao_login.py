"""Open Doubao for manual login and save the local MCP session."""

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from studio.doubao import bundled_service, local_account_file

LOGIN_URL = "https://www.doubao.com/"
COOKIE_NAMES = {"sessionid", "sessionid_ss", "ttwid", "passport_csrf_token",
                "passport_csrf_token_default", "sid_guard", "uid_tt", "uid_tt_ss"}


def save_session(cookies):
    account_file = local_account_file()
    account_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {"active": "local", "accounts": [{"name": "local", "cookies": cookies}]}
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=account_file.parent,
                                prefix="accounts-", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=True)
        temporary.replace(account_file)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def login(timeout):
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as playwright:
        for channel in ("chrome", "msedge", None):
            try:
                browser = playwright.chromium.launch(channel=channel, headless=False)
                break
            except Error:
                continue
        else:
            raise RuntimeError("无法打开 Chrome 或 Edge，请确认本机浏览器已安装。")

        try:
            context = browser.new_context(locale="zh-CN")
            page = context.new_page()
            print("请在豆包窗口点击登录，扫码或使用页面提供的登录方式。", flush=True)
            try:
                page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
            except Error:
                print("页面未完成加载，可在浏览器地址栏重试 www.doubao.com。", flush=True)
            end = time.monotonic() + timeout
            while browser.is_connected() and time.monotonic() < end:
                cookies = {item["name"]: item["value"] for item in context.cookies([LOGIN_URL])
                           if item["name"] in COOKIE_NAMES and item["value"]}
                if cookies.get("sessionid"):
                    save_session(cookies)
                    print("豆包登录态已保存。现在可以回小刘工坊生成图片或视频。", flush=True)
                    return 0
                time.sleep(1)
        finally:
            if browser.is_connected():
                browser.close()
    print("未取得豆包登录态。可以重新运行脚本再登录。", flush=True)
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=360, help="登录等待时间（秒）")
    args = parser.parse_args()
    if not 30 <= args.timeout <= 900:
        parser.error("--timeout 必须在 30 到 900 秒之间")
    if importlib.util.find_spec("playwright") is None:
        _, python = bundled_service()
        if not python.is_file() or Path(sys.executable).resolve() == python.resolve():
            print("未找到豆包本地环境，请检查 integrations/doubao-web-mcp/.venv。", file=sys.stderr)
            return 1
        return subprocess.call([str(python), "-u", str(Path(__file__).resolve()), *sys.argv[1:]],
                               env={**os.environ, "PYTHONUTF8": "1"})
    try:
        return login(args.timeout)
    except Exception:
        print("豆包登录未完成。请确认浏览器窗口保持打开，再重新运行脚本。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
