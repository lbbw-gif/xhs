"""Tab routing without any browser connection or platform request."""
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from xhs_assistant.integrations import xhs_page


@pytest.mark.parametrize('urls,chosen', [
    ([], None),
    (['https://creator.xiaohongshu.com/publish/publish?target=video'], None),
    (['https://creator.xiaohongshu.com/publish/update?target=image'], None),
    (['https://example.com/publish/publish?target=image'], None),
    ([xhs_page.PUBLISH], 0),
    (['https://creator.xiaohongshu.com/publish/publish?target=image&from=homepage#top'], 0),
    (['https://creator.xiaohongshu.com/publish/publish?target=video', xhs_page.PUBLISH], 1),
    ([xhs_page.PUBLISH, xhs_page.PUBLISH], 0),
])
def test_connect_reuses_first_image_tab_or_opens_one(monkeypatch, urls, chosen):
    pages = [Mock(url=url) for url in urls]
    existing = list(pages)
    created = []
    def new_page():
        page = Mock(url='about:blank')
        page.goto.side_effect = lambda url, **kw: setattr(page, 'url', url)
        pages.append(page); created.append(page)
        return page
    context = Mock(pages=pages)
    context.new_page.side_effect = new_page
    @contextmanager
    def browser(self, *args):
        yield context
    monkeypatch.setattr(xhs_page.XhsAdapter, 'browser', browser)
    monkeypatch.setattr(xhs_page, 'read_account', lambda page: {'account_id': 'test'})
    account = dict(base_url='unused', profile_id='four', account_id='test')
    with xhs_page.XhsAdapter().connect(account) as adapter:
        selected = created[-1] if chosen is None else existing[chosen]
        assert adapter.page is selected
        selected.bring_to_front.assert_called_once()
    assert len(created) == (2 if chosen is None else 1)  # Home helper plus optional editor.
    if chosen is None:
        selected.goto.assert_called_once_with(xhs_page.PUBLISH, wait_until='domcontentloaded', timeout=30000)
    for page in existing:
        page.goto.assert_not_called()
        page.close.assert_not_called()
    selected.close.assert_not_called()
    created[0].close.assert_called_once()
