"""Local BitBrowser connection; never close the user's browser."""
from __future__ import annotations
import json
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener


class BitBrowser:
    def __init__(self, base_url="http://127.0.0.1:54345", timeout=8):
        parts = urlsplit(base_url)
        if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
            raise ValueError("仅允许本机比特浏览器接口")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}))

    def _post(self, endpoint, payload):
        from ..development_safety import reject_real_account
        reject_real_account()
        return self._request(endpoint, payload)

    def _request(self, endpoint, payload):
        request = Request(self.base_url + endpoint, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"})
        with self.opener.open(request, timeout=self.timeout) as response:
            result = json.load(response)
        if result.get("success") is not True:
            # Do not copy the raw response; it may include credentials.
            raise RuntimeError("比特浏览器接口未返回成功：" + endpoint)
        return result.get("data")

    def profiles(self):
        profiles = []
        for page in range(100):
            result = self._post("/browser/list", {"page": page, "pageSize": 50})
            rows = result.get("list", []) if isinstance(result, dict) else []
            profiles.extend({"id": r["id"], "seq": r.get("seq")} for r in rows)
            if len(rows) < 50:
                return profiles
        raise RuntimeError("环境列表超出本次验证范围")

    def running(self):
        return self._post("/browser/pids/all", {}) or {}

    def open_selected(self, sequence: int):
        matches = [p for p in self.profiles() if str(p["seq"]) == str(sequence)]
        if len(matches) != 1:
            raise ValueError("窗口序号不存在或不唯一")
        return self.open_profile(matches[0]['id'])

    def open_profile(self, profile_id):
        if not profile_id or sum(p['id'] == profile_id for p in self.profiles()) != 1:
            raise ValueError('已配置的浏览器环境不存在，请重新选择。')
        info = self._post("/browser/open", {"id": profile_id})
        endpoint = info.get("http", "")
        if not endpoint.startswith("http"):
            endpoint = "http://" + endpoint
        parts = urlsplit(endpoint)
        if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or parts.username or parts.password:
            raise ValueError("拒绝连接非本机调试地址")
        return endpoint

    def probe(self, sequence: int | None = None):
        profiles = self.profiles()
        report = {"api_reachable": True, "sequences": [p["seq"] for p in profiles],
                  "running_count_before": len(self.running()), "page_connection": "not_requested"}
        if sequence is None:
            return report
        from playwright.sync_api import sync_playwright
        endpoint = self.open_selected(sequence)
        pages = []
        # Context manager disconnects the client; do not close the user's browser.
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(endpoint, timeout=30_000)
            for context in browser.contexts:
                for page in context.pages:
                    parts = urlsplit(page.url)
                    pages.append({"origin": f"{parts.scheme}://{parts.netloc}", "title": page.title()})
        report.update(page_connection="connected", selected_sequence=sequence, pages=pages,
                      operations="read title/url only; no navigation, editing, publishing or close")
        return report
