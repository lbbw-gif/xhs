"""Synthetic UI only: fresh Chrome, dead proxy, exact local-file response allowlist."""
from pathlib import Path
from urllib.parse import urlsplit
from datetime import datetime, timedelta, timezone
import socket

import pytest
from playwright.sync_api import sync_playwright
from offline_browser import OfflineBrowser, launch_offline


FOLDER = Path(__file__).resolve().parents[1] / 'prototypes/multi-window-publish-demo'


@pytest.fixture
def demo(offline_test_boundary, tmp_path):
    with socket.socket() as proxy, sync_playwright() as pw:
        proxy.bind(('127.0.0.1', 0))
        browser = launch_offline(pw, offline_test_boundary, Path('C:/Program Files/Google/Chrome/Application/chrome.exe'), proxy.getsockname()[1])
        context = OfflineBrowser(browser).new_context()
        unexpected = []
        def serve(route):
            url = urlsplit(route.request.url)
            filename = url.path.lstrip('/')
            if url.netloc == 'demo.invalid' and filename in ('index.html', 'app.js', 'style.css') and route.request.method == 'GET':
                mime = {'index.html': 'text/html', 'app.js': 'text/javascript', 'style.css': 'text/css'}[filename]
                route.fulfill(content_type=mime+'; charset=utf-8', body=(FOLDER/filename).read_text(encoding='utf-8'))
            else:
                unexpected.append(route.request.url)
                route.abort()
        context.route('**/*', serve)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.clock.install()
        page.clock.pause_at(datetime.now(timezone.utc) + timedelta(seconds=1))
        page.goto('http://demo.invalid/index.html')
        try:
            yield page, tmp_path
            assert not errors, errors
            assert not unexpected, unexpected
        finally:
            browser.close()


def set_gap(page, low=0, high=0):
    page.locator('#min-gap').fill(str(low))
    page.locator('#max-gap').fill(str(high))
    page.locator('#max-gap').press('Tab')


def generate(page):
    page.locator('#generate').click()


def scenario(page, value):
    page.locator('#scenario-open').click()
    page.locator(f'[name=scene][value={value}]').check()
    page.locator('#scene-save').click()


def test_allocation_editing_and_layout(demo):
    page, folder = demo
    page.screenshot(path=str(folder/'initial.png'), full_page=True)
    generate(page)
    assert page.locator('#rows tr').count() == 12
    assert page.evaluate('plan().jobs.map(j=>j.win)') == [1, 2, 3, 4]*3
    assert page.evaluate('new Set(plan().jobs.map(j=>j.id)).size') == 12
    page.locator('[data-filter="2"]').click()
    assert page.locator('#rows tr').count() == 3
    page.locator('[data-move="ear-2"]').select_option('1')
    assert page.evaluate('plan().windows.map(w=>w.quota)') == [4, 2, 3, 3]
    page.locator('#all-filter').click()
    page.locator('[data-down="ear-1"]').click()
    assert page.evaluate('plan().jobs.filter(j=>j.win===1)[0].id') == 'ear-2'
    page.locator('[data-remove="ear-2"]').click()
    assert page.locator('#selected-count').inner_text() == '11'
    page.locator('[data-preview="ear-1"]').click()
    assert page.locator('#preview').is_visible()
    page.locator('[data-close=preview]').click()
    for width in (1440, 1100, 960, 680):
        page.set_viewport_size({'width': width, 'height': 950})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        page.screenshot(path=str(folder/f'assigned-{width}.png'), full_page=True)
    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.evaluate("document.body.style.zoom='1.5'")
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=str(folder/'zoom-150.png'), full_page=True)


def test_selection_shortage_surplus_and_validation(demo):
    page, _ = demo
    page.locator('#choose').click()
    assert page.locator('[data-pick="ear-17"]').is_disabled()
    assert page.locator('[data-pick="ear-18"]').is_disabled()
    page.locator('[data-pick="ear-11"]').uncheck()
    page.locator('[data-pick="ear-12"]').uncheck()
    page.locator('#pick-save').click()
    generate(page)
    assert '不一致' in page.locator('#error').inner_text()
    page.locator('#shrink').click()
    assert '1 号 3 篇，2 号 3 篇，3 号 2 篇，4 号 2 篇' in page.locator('#confirm-text').inner_text()
    page.locator('#confirm-ok').click()
    generate(page)
    assert page.locator('#rows tr').count() == 10
    page.locator('#choose').click()
    page.locator('#pick-all').click()
    page.locator('#pick-save').click()
    assert '多选 6 篇' in page.locator('#balance').inner_text()
    assert page.locator('#start').is_disabled()
    set_gap(page, 9, 2)
    assert page.locator('#generate').is_disabled()
    assert '最小值不能大于最大值' in page.locator('#error').inner_text()
    set_gap(page, 1, 2)
    page.locator('#track').select_option('home')
    generate(page)
    assert page.evaluate('plan().jobs.every(j=>j.id.startsWith("home-")&&[5,6].includes(j.win))')


def test_round_robin_success_pause_archive_and_save(demo):
    page, folder = demo
    set_gap(page)
    generate(page)
    page.locator('#start').click()
    assert page.locator('#choose').is_disabled()
    assert page.locator('#track').is_disabled()
    page.locator('#pause').click()
    assert page.locator('#plan-state').inner_text() == '正在暂停'
    page.clock.run_for(3800)
    assert page.evaluate('plan().run') == 'paused'
    assert page.evaluate('plan().jobs[0].status') == 'success'
    page.reload()
    assert page.evaluate('plan().run') == 'paused'
    page.locator('#start').click()
    page.clock.run_for(46000)
    assert page.evaluate('plan().run') == 'complete'
    assert page.evaluate('plan().jobs.every(j=>j.status==="success")')
    page.screenshot(path=str(folder/'complete.png'), full_page=True)
    page.locator('#new-plan').click()
    page.locator('#confirm-ok').click()
    assert page.evaluate('state.archives[0].jobs.length') == 12
    assert page.evaluate('plan().selected.every(id=>!state.records[id])')
    page.locator('#choose').click()
    assert page.locator('[data-pick="ear-1"]').is_disabled()


def test_failure_window_hold_and_uncertain_do_not_retry(demo):
    page, folder = demo
    set_gap(page)
    generate(page)
    scenario(page, 'failed')
    page.locator('#start').click()
    page.clock.run_for(3800)
    assert page.evaluate('plan().jobs[0].status') == 'failed'
    scenario(page, 'window')
    page.clock.run_for(4000)
    assert page.evaluate('plan().windows.find(w=>w.id===2).held')
    assert page.evaluate('plan().jobs.find(j=>j.id==="ear-2").status') == 'queued'
    scenario(page, 'uncertain')
    page.clock.run_for(4000)
    assert page.evaluate('plan().jobs.find(j=>j.id==="ear-3").status') == 'uncertain'
    page.clock.run_for(35000)
    assert page.evaluate('plan().run') == 'paused'
    assert page.evaluate('plan().jobs.filter(j=>j.status==="queued").length') == 3
    assert page.evaluate('plan().jobs.find(j=>j.id==="ear-5").status') == 'success'
    page.screenshot(path=str(folder/'window-held.png'), full_page=True)
    page.locator('[data-recover="2"]').click()
    page.locator('#start').click()
    page.clock.run_for(15000)
    assert page.evaluate('plan().run') == 'complete'
    assert page.evaluate('plan().jobs[0].status') == 'failed'
    assert page.evaluate('plan().jobs.find(j=>j.id==="ear-3").status') == 'uncertain'


def test_interruption_preserves_wait_and_end_cancels_only_pending(demo):
    page, _ = demo
    set_gap(page, 3, 5)
    generate(page)
    page.locator('#start').click()
    page.reload()
    assert page.evaluate('plan().run') == 'paused'
    assert page.evaluate('plan().jobs[0].status') == 'uncertain'
    due = page.evaluate('plan().windows[0].due')
    assert 179000 <= page.evaluate('plan().windows[0].due-now(plan())') <= 300000
    page.reload()
    assert page.evaluate('plan().windows[0].due') == due
    page.locator('#start').click()
    page.clock.run_for(12500)
    assert page.locator('#fast').is_enabled()
    earliest = page.evaluate('Math.min(...plan().windows.map(w=>w.due))')
    page.locator('#fast').click()
    assert page.evaluate('plan().windows.find(w=>w.id===plan().jobs.find(j=>j.id===plan().active.id).win).due') == earliest
    page.locator('#stop').click()
    page.locator('#confirm-ok').click()
    page.clock.run_for(4000)
    assert page.evaluate('plan().run') == 'ended'
    assert page.evaluate('plan().jobs[0].status') == 'uncertain'
    assert page.evaluate('plan().jobs.filter(j=>j.status==="cancelled").length') == 7


def test_last_item_pause_ends_and_local_file_launcher_persists(demo):
    page, _ = demo
    # Exercise the actual double-click entry, with only these three local files allowed.
    allowed = { (FOLDER/name).as_uri(): name for name in ('index.html', 'app.js', 'style.css') }
    def local_file(route):
        name = allowed.get(route.request.url)
        if name:
            mime = {'index.html': 'text/html', 'app.js': 'text/javascript', 'style.css': 'text/css'}[name]
            route.fulfill(content_type=mime+'; charset=utf-8', body=(FOLDER/name).read_text(encoding='utf-8'))
        else:
            route.abort()
    page.route('file:///**', local_file)
    page.goto((FOLDER/'index.html').as_uri())
    page.locator('#choose').click()
    page.locator('#pick-clear').click()
    page.locator('[data-pick="ear-1"]').check()
    page.locator('#pick-save').click()
    page.locator('#shrink').click()
    page.locator('#confirm-ok').click()
    generate(page)
    page.reload()
    assert page.locator('#rows tr').count() == 1
    page.locator('#start').click()
    page.locator('#pause').click()
    page.clock.run_for(4000)
    assert page.evaluate('plan().run') == 'complete'
    assert page.locator('#new-plan').is_visible()
