"""Shared same-host CDP attachment; callers enforce endpoint authorization."""


def connect_local_browser(browser_type, endpoint):
    return browser_type.connect_over_cdp(endpoint, timeout=30000, is_local=True)
