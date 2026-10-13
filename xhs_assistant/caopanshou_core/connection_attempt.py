"""One evidence-backed getWebpageById body attempt (E03 W1, 34–398).

No transport, browser imports, retries or production entry-point wiring here.
All effects are explicit injected dependencies. The original outer retry wrapper
and setup_browser lifecycle are NOT implemented by this module.
"""


def construct_page_attempt(profile_id, arguments, *, open_browser,
                           options_factory, page_factory):
    # Host adaptation: existing selected environments only; never allow the
    # original openBrowser(None) -> createOrUpdateBrowser path.
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError('必须提供已选择的比特环境 ID')
    response = None
    try:
        response = open_browser(profile_id, arguments)
        options = options_factory()
        # These are the fields the original consumes, regardless of their names
        # in API documentation. Do not silently substitute another field.
        options.set_browser_path(response['data']['driver'])
        options.set_address(response['data']['http'])
        return page_factory(chromium_options=options)
    except Exception:
        # Host adaptation: don't copy full Bit response/msg into logs or errors.
        # Preserve original error category, but let process-control exceptions
        # propagate rather than catching the source's bare-except BaseException.
        if response and response.get('success') == False and response.get('msg'):
            raise ConnectionError('比特窗口返回连接错误') from None
        raise RuntimeError('比特窗口连接构造失败') from None


class PageConnector:
    """Original getWebpageById wrapper: 2 attempts, randint 1000–2000 ms.

    Called only during initial window acquisition, never after submit or to
    restart a failed article. No implicit production defaults are provided.
    """
    def __init__(self, *, open_browser, options_factory, page_factory, sleep, randint):
        self.open_browser, self.options_factory = open_browser, options_factory
        self.page_factory, self.sleep, self.randint = page_factory, sleep, randint

    def __call__(self, profile_id, arguments):
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise ValueError('必须提供已选择的比特环境 ID')
        for attempt in range(2):
            try:
                return construct_page_attempt(profile_id, arguments,
                    open_browser=self.open_browser, options_factory=self.options_factory,
                    page_factory=self.page_factory)
            except Exception:
                if attempt == 1:
                    raise
                self.sleep(self.randint(1000, 2000) / 1000)
