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


def _build_paginated_goods_html(total, *, with_arrows=True, next_disabled=False):
    headers = ''.join([
        '<div class="d-th" style="grid-row:1;grid-column:1">笔记信息</div>',
        '<div class="d-th" style="grid-row:1;grid-column:2">关联商品</div>',
        '<div class="d-th" style="grid-row:1;grid-column:3">发布时间</div>',
    ])
    arrows_before = (
        '<div class="d-pagination-page disabled"><span class="d-icon"><svg></svg></span></div>'
        '<div class="d-pagination-page"><span class="d-pagination-page-content">1</span></div>'
        '<div class="d-pagination-page"><span class="d-pagination-page-content">2</span></div>'
        f'<div id="next-btn" class="d-pagination-page{" d-pagination-page-disabled" if next_disabled else ""}">'
        '<span class="d-icon"><svg></svg></span></div>'
        if with_arrows else ''
    )
    return f"""
        <base href="http://127.0.0.1/">
        <div><span>统计时间</span><span>2026-11-27</span></div>
        <div>全部自营账号</div>
        <section id="notes">
          <div>商品笔记列表</div>
          <div>发布时间 近1日</div>
          <div class="d-table" style="display:grid">{headers}<div id="rows"></div></div>
          <div class="d-pagination" style="display:none">
            <button title="下一页" disabled>隐藏的分页器</button>
          </div>
          <div class="d-pagination">
            <div>共 {total} 条，2 页</div>
            <div>{arrows_before}</div>
            <div>跳至</div>
            <div class="d-pagination-goto"><div class="d-input"><div class="d-input-number-main">
              <input id="goto-input" type="text">
            </div></div></div>
            <div>页</div>
          </div>
        </section>
    """


def _install_paginated_rows_script(page, total, *, next_disabled=False):
    page.evaluate("""({total, nextDisabled}) => {
        const timer = window.setTimeout.bind(window);
        window.setTimeout = (callback, _delay) => timer(callback, 0);
        window.chrome.runtime = {onMessage: {addListener() {}}};

        const table = document.querySelector('.d-table');
        const headers = [...table.querySelectorAll('.d-th')].map(el => el.outerHTML).join('');
        const productId = 'c'.repeat(24);
        const renderPage = (startIdx, count) => {
            const cells = [];
            for (let i = 0; i < count; i++) {
                const idx = startIdx + i;
                const row = i + 2;
                const noteId = idx.toString(16).padStart(24, '0');
                cells.push(
                    `<div class="d-td" style="grid-row:${row};grid-column:1">` +
                    `<a href="/discovery/item/${noteId}">标题${idx}<br>作者${idx}<br>笔记ID：${noteId}</a></div>` +
                    `<div class="d-td" style="grid-row:${row};grid-column:2">` +
                    `<a href="/app-datacenter/good-data/detail/${productId}/goods/holder">商品</a></div>` +
                    `<div class="d-td" style="grid-row:${row};grid-column:3">2026-11-27 12:00:00</div>`
                );
            }
            table.innerHTML = headers + cells.join('');
        };
        renderPage(1, Math.min(10, total));

        const nextBtn = document.querySelector('#next-btn');
        if (nextBtn && !nextDisabled) {
            nextBtn.onclick = () => {
                renderPage(11, total - 10);
                nextBtn.classList.add('disabled');
            };
        }
        const gotoInput = document.querySelector('#goto-input');
        if (gotoInput) {
            gotoInput.addEventListener('keydown', event => {
                if (event.key === 'Enter' && gotoInput.value === '2') {
                    renderPage(11, total - 10);
                }
            });
        }
    }""", {'total': total, 'nextDisabled': next_disabled})


def test_daily_collection_paginates_delight_next_button(page):
    page.set_content(_build_paginated_goods_html(12, with_arrows=True))
    _install_paginated_rows_script(page, 12)
    page.add_script_tag(content=(Path(__file__).parents[1] / 'edge-qianfan/goods.js').read_text(encoding='utf-8'))
    result = page.evaluate("""() => {
        check = () => {};
        return collect({target: '2026-11-27'});
    }""")
    assert result['verified'] is True
    assert result['actual'] == '2026-11-27'
    assert len(result['entries']) == 12
    assert len({entry['id'] for entry in result['entries']}) == 12


@pytest.mark.parametrize('with_arrows, next_disabled, expected_ok', [
    (False, False, True),
    (True, True, False),
])
def test_daily_collection_paginates_delight_goto_input_and_respects_disabled(page, with_arrows, next_disabled, expected_ok):
    page.set_content(_build_paginated_goods_html(12, with_arrows=with_arrows, next_disabled=next_disabled))
    _install_paginated_rows_script(page, 12, next_disabled=next_disabled)
    page.add_script_tag(content=(Path(__file__).parents[1] / 'edge-qianfan/goods.js').read_text(encoding='utf-8'))
    result = page.evaluate("""() => {
        check = () => {};
        return collect({target: '2026-11-27'});
    }""")
    if expected_ok:
        assert result['verified'] is True
        assert len(result['entries']) == 12
        assert len({entry['id'] for entry in result['entries']}) == 12
    else:
        assert result['reason'] == '找不到可用的分页控件。'


def test_qianfan_reads_titleless_note_without_confusing_author_and_title(page):
    note = '6b0e4e64000000002c03b64a'
    missing_author_note = '6b0e4e64000000002c03b64b'
    product = 'c' * 24
    page.set_content(f"""
        <base href="http://127.0.0.1/">
        <div id="list"><div>共 1 条，1 页</div>
          <div class="d-table" style="display:grid">
            <div class="d-th" style="grid-row:1;grid-column:1">笔记信息</div>
            <div class="d-th" style="grid-row:1;grid-column:2">关联商品</div>
            <div class="d-th" style="grid-row:1;grid-column:3">发布时间</div>
            <div class="d-td" style="grid-row:2;grid-column:1">
              <a href="/discovery/item/{note}">
                <span><svg></svg></span><br>
                <span>Sylux.予光</span><br>笔记ID: {note}
              </a>
            </div>
            <div class="d-td" style="grid-row:2;grid-column:2">
              <a href="/app-datacenter/good-data/detail/{product}/goods/holder">商品</a>
            </div>
            <div class="d-td" style="grid-row:2;grid-column:3">2026-12-01 12:34:44</div>
          </div>
        </div>
    """)
    page.evaluate("() => { window.chrome = {runtime: {onMessage: {addListener() {}}}}; }")
    page.add_script_tag(content=(Path(__file__).parents[1] / 'edge-qianfan/goods.js').read_text(encoding='utf-8'))
    result = page.evaluate("() => readPage(document.querySelector('#list'), '2026-12-01')")
    assert result['entries'] == [{
        'id': note,
        'account_name': 'Sylux.予光',
        'title': '',
        'published_at': '2026-12-01T12:34:44',
        'products': [product],
    }]
    # Missing both title and author must still fail verification
    err = page.evaluate(f"() => {{ try {{ parseNoteInfo(['笔记ID: {missing_author_note}'], '{missing_author_note}'); return ''; }} catch (e) {{ return e.message; }} }}")
    assert err == '无法唯一核验发布账号昵称。'


@pytest.mark.parametrize('history', [False, True])
def test_normal_collection_checks_publish_day_with_or_without_blue_link_marker(page, history):
    def cell(row, column, html):
        tag = 'd-th' if row == 1 else 'd-td'
        return f'<div class="{tag}" style="grid-row:{row};grid-column:{column}">{html}</div>'

    def note(row, identity, day, blue):
        actions = '<a><span>笔记详情</span></a>' + ('<a><span>笔记蓝链</span></a>' if blue else '')
        return ''.join([
            cell(row, 1, f'<a href="/discovery/item/{identity*24}">标题✨<br>测试账号<br>笔记ID：{identity*24}</a>'),
            cell(row, 2, f'2026-11-{day} 20:00:00'),
            cell(row, 3, actions),
        ])

    headers = ''.join(cell(1, i, name) for i, name in enumerate(('笔记信息', '发布时间', '操作'), 1))
    page.set_content(f"""
        <base href="http://127.0.0.1/">
        <button>自定义</button>
        <div><span>统计时间：</span><span id="range">2026-11-{15 if history else 14}</span></div>
        <div>全部自营账号</div>
        <div id="picker" hidden><div>2026 年 11 月</div>
          <div><div><div><div class="calendar-dayCell">14</div></div></div></div>
        </div>
        <section class="note-list"><span>普通笔记列表</span><div class="d-table" style="display:grid">
          {headers}{note(2, 'a', 14, True)}{note(3, 'b', 13, True)}{note(4, 'c', 14, False)}
        </div><div>共 3 条，1 页</div></section>
    """)
    page.evaluate("""() => {
        const timer = window.setTimeout.bind(window);
        window.setTimeout = callback => timer(callback, 0);
        let clicks = 0;
        const picker = document.querySelector('#picker');
        document.querySelector('button').onclick = () => { picker.hidden = false; };
        picker.querySelector('.calendar-dayCell').onclick = () => {
            if (++clicks === 2) {
                picker.hidden = true;
                document.querySelector('#range').textContent = '2026-11-14 至 2026-11-14';
            }
        };
        window.chrome.runtime = {onMessage: {addListener() {}}};
    }""")
    page.add_script_tag(content=(Path(__file__).parents[1] / 'edge-qianfan/goods.js').read_text(encoding='utf-8'))
    result = page.evaluate("""history => {
        check = () => {};
        return collect({history, includeNormal: true, normal: true, target: '2026-11-14'});
    }""", history)
    assert result['verified'] is True
    assert result['entries'] == [{
        'id': identity*24, 'account_name': '测试账号', 'title': '标题✨',
        'published_at': '2026-11-14T20:00:00', 'products': [], 'kind': 'blue_link',
    } for identity in ('a', 'c')]

    page.locator('.d-table').evaluate("(table) => { table.nextElementSibling.remove(); table.remove(); }")
    page.locator('.note-list').evaluate("(panel) => panel.append('暂无相关数据')")
    empty = page.evaluate("() => collect({normal: true, target: '2026-11-14'})")
    assert empty['verified'] is True and empty['entries'] == []
