"""Exercise the extension against a local CSS-grid note list."""
from pathlib import Path
import socket

import pytest
from playwright.sync_api import sync_playwright

from offline_browser import OfflineBrowser, launch_offline


@pytest.fixture
def page(offline_test_boundary):
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(pw, offline_test_boundary,
            Path('C:/Program Files/Google/Chrome/Application/chrome.exe'), proxy.getsockname()[1])
        try:
            yield OfflineBrowser(browser).new_context().new_page()
        finally:
            browser.close()


@pytest.mark.parametrize('day,product,result', [
    (13, False, 0),
    (14, True, 1),
    (14, False, '商品 ID 无法核验'),
])
def test_historical_collection_uses_publish_day(page, day, product, result):
    product_link = '<a href="/app-datacenter/good-data/detail/' + 'c' * 24 + '/goods/holder">商品</a>'

    def cell(row, column, html):
        kind = 'd-th' if row == 1 else 'd-td'
        return f'<div class="{kind}" style="grid-row:{row};grid-column:{column}">{html}</div>'

    def note(row, identity, published_day, goods):
        return ''.join([
            cell(row, 1, f'<a href="/discovery/item/{identity * 24}">标题<br>测试作者 ID:1234</a>'),
            cell(row, 2, goods),
            cell(row, 3, f'2026-11-{published_day} 20:00:00'),
        ])

    headers = ''.join(cell(1, column, label) for column, label in
                      enumerate(('笔记信息', '关联商品', '发布时间'), 1))
    page.set_content(f"""
        <base href="http://127.0.0.1/">
        <button>自定义</button>
        <div><span>统计时间</span><span id="range">2026-11-15</span></div>
        <div>全部自营账号</div>
        <div id="picker" hidden><div>2026 年 11 月</div>
          <div><div><div><div class="calendar-dayCell">14</div></div></div></div>
        </div>
        <section><div>笔记列表</div><div class="d-table" style="display:grid">
          {headers}{note(2, 'a', 13, product_link)}{note(3, 'b', day, product_link if product else '')}
        </div><div>共 2 条，1 页</div></section>
    """)
    page.evaluate("""() => {
        let clicks = 0;
        const picker = document.querySelector('#picker');
        document.querySelector('button').onclick = () => { picker.hidden = false; };
        picker.querySelector('.calendar-dayCell').onclick = () => {
            if (++clicks === 2) {
                picker.hidden = true;
                document.querySelector('#range').textContent = '2026-11-14~2026-11-14';
            }
        };
        window.chrome.runtime = {onMessage: {addListener() {}}};
    }""")
    page.add_script_tag(content=(Path(__file__).parents[1] / 'edge-qianfan/goods.js').read_text(encoding='utf-8'))
    output = page.evaluate("""async () => {
        check = () => {};
        return collect({history: true, target: '2026-11-14'}).catch(error => ({reason: error.message}));
    }""")
    if isinstance(result, int):
        assert output['actual'] == '2026-11-14'
        assert f'发布 {result} 篇' in output['reason']
        assert [note['id'] for note in output['entries']] == ['b' * 24] * result
    else:
        assert result in output['reason']


@pytest.mark.parametrize('list_ready', [True, False])
@pytest.mark.parametrize('heading', ['笔记列表', '商品笔记列表'])
def test_daily_collection_waits_for_list_after_statistics_date(page, list_ready, heading):
    page.set_content(f"""
        <div><div>统计时间</div>2026-11-16</div>
        <div>全部自营账号</div>
        <section id="notes"><div>{heading}</div><div>发布时间 近1日</div>
          <div>笔记信息</div><div>关联商品</div><div>暂无笔记</div>
        </section>
    """)
    page.evaluate("""listReady => {
        const section = document.querySelector('#notes');
        section.hidden = true;
        let ticks = 0;
        const timer = window.setTimeout.bind(window);
        window.setTimeout = (callback, delay) => timer(() => {
            if (listReady && delay === 500 && ++ticks === 23) section.hidden = false;
            callback();
        }, 0);
        window.chrome.runtime = {onMessage: {addListener() {}}};
    }""", list_ready)
    page.add_script_tag(content=(Path(__file__).parents[1] / 'edge-qianfan/goods.js').read_text(encoding='utf-8'))
    result = page.evaluate("""() => {
        check = () => {};
        return collect({target: '2026-11-16'});
    }""")
    assert result['actual'] == '2026-11-16'
    if list_ready:
        assert result['verified'] is True and result['entries'] == []
    else:
        assert '等候笔记列表加载超时' in result['reason']


@pytest.mark.parametrize('author_role', [True, False])
def test_qianfan_reads_author_without_opening_account_popup(page, author_role):
    note = '6a' * 12
    product = 'c' * 24
    page.set_content(f"""
        <base href="http://127.0.0.1/">
        <div id="popup" hidden><div>ID: 18483756605</div><div>点击可复制</div></div>
        <div id="list"><div>共 1 条，1 页</div>
          <div class="d-table" style="display:grid">
            <div class="d-th" style="grid-row:1;grid-column:1">笔记信息</div>
            <div class="d-th" style="grid-row:1;grid-column:2">关联商品</div>
            <div class="d-th" style="grid-row:1;grid-column:3">发布时间</div>
            <div class="d-td" style="grid-row:2;grid-column:1">
              <a href="/discovery/item/{note}">
                <span role="button">标题</span><br>
                <span id="author" {'role="button"' if author_role else ''}>测试作者</span><br>笔记ID：{note}
              </a>
            </div>
            <div class="d-td" style="grid-row:2;grid-column:2">
              <a href="/app-datacenter/good-data/detail/{product}/goods/holder">商品</a>
            </div>
            <div class="d-td" style="grid-row:2;grid-column:3">2026-11-17 15:02:33</div>
          </div>
        </div>
    """)
    page.evaluate("""() => {
        const popup = document.querySelector('#popup');
        const author = document.querySelector('#author');
        author.onclick = event => {
            event.preventDefault();
            popup.hidden = false;
        };
        author.onmouseover = () => { popup.hidden = false; };
        window.chrome.runtime = {onMessage: {addListener() {}}};
    }""")
    page.add_script_tag(content=(Path(__file__).parents[1] / 'edge-qianfan/goods.js').read_text(encoding='utf-8'))
    result = page.evaluate("() => readPage(document.querySelector('#list'), '2026-11-17')")
    assert result['entries'][0]['account_name'] == '测试作者'
    assert 'account_id' not in result['entries'][0]
    assert result['entries'][0]['id'] == note
    assert page.locator('#popup').is_hidden()
