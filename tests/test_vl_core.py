"""Recovered offline behavioral tests; networking blocked by conftest."""
from datetime import datetime
from pathlib import Path
import threading
import requests
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xhs_assistant.vl_core import rpa_bitbrowser_api as api
from xhs_assistant.vl_core import rpa_multithreading_run as session
from xhs_assistant.vl_core import rpa_error_utils as errors
from xhs_assistant.vl_core import tools
from xhs_assistant.vl_core import rpa_interaction as interaction
from xhs_assistant.vl_core import rpa_mouse_scroll as mouse
from xhs_assistant.vl_core import rpa_platform_xhs as xhs
from xhs_assistant.vl_core.rpa_error_types import *
from xhs_assistant.vl_core.rpa_status_types import *
clipboard=tools.pyperclip
def denied(*args, **kwargs):
    raise AssertionError('forbidden operation')
def response(data, status=200):
    return SimpleNamespace(status_code=status, ok=200 <= status < 400,
                           json=Mock(return_value=data), text='synthetic')

class ApiTests(unittest.TestCase):
    def setUp(self):
        api.set_rate_limiter(Mock(acquire=Mock(return_value=True)))
        self.log = Mock()

    def test_health(self):
        with patch.object(requests, 'post', return_value=response({'success': True})) as post:
            self.assertTrue(api.check_bitbrowser_port(54345))
            post.assert_called_once_with('http://127.0.0.1:54345/health', json={}, timeout=3)

    def test_health_malformed(self):
        with patch.object(requests, 'post', side_effect=ValueError('bad json')):
            self.assertFalse(api.check_bitbrowser_port(54345))

    def test_list_retries_and_original_first_page(self):
        with patch.object(requests, 'post', side_effect=[requests.Timeout(), response({'success': True, 'data': {'list': [1]}})]) as post, patch.object(api.time, 'sleep') as sleep:
            self.assertEqual(api.get_concise_browser_list(self.log, 54345), [1])
            self.assertEqual(post.call_count, 2)
            self.assertEqual(post.call_args.kwargs, {'json': {'page': 0, 'pageSize': 100}, 'timeout': 8})
            sleep.assert_called_once_with(0.8)

    def test_list_failure_is_none(self):
        with patch.object(requests, 'post', return_value=response({'success': False}, 500)), patch.object(api.time, 'sleep') as sleep:
            self.assertIsNone(api.get_concise_browser_list(self.log, 54345))
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [0.8, 1.6])

    def test_strict_seq(self):
        with patch.object(api, 'get_concise_browser_list', return_value=[{'seq': 3, 'id': 'synthetic'}]):
            self.assertIsNone(api.find_window_by_seq(self.log, '3', 54345))
            self.assertEqual(api.find_window_by_seq(self.log, 3, 54345),
                             dict(port=54345, id='synthetic', name='未命名', status=0))

    def test_open_payload(self):
        with patch.object(requests, 'post', return_value=response({'success': True, 'data': {'ws': 'fake-ws'}})) as post:
            self.assertEqual(api.open_browser_and_get_ws(self.log, 54345, 'b', ['arg']), 'fake-ws')
            self.assertEqual(post.call_args.kwargs, {'json': {'id': 'b', 'queue': True, 'args': ['arg']}, 'timeout': 20})

    def test_open_missing_ws_retries_then_raises(self):
        with patch.object(requests, 'post', return_value=response({'success': True, 'data': {}})) as post, patch.object(api.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, '打开浏览器失败'):
                api.open_browser_and_get_ws(self.log, 54345, 'b')
            self.assertEqual(post.call_count, 3)

    def test_ports_failure_is_empty_dict(self):
        with patch.object(requests, 'post', side_effect=requests.ConnectionError()), patch.object(api.time, 'sleep'):
            self.assertEqual(api.get_debug_ports(), {})

    def test_running_window_reuses_port(self):
        with patch.object(api, 'get_debug_ports', return_value={'b': '12345'}), patch.object(api, 'get_ws_from_debug_port', return_value='fake-ws') as ws, patch.object(api, 'open_browser_and_get_ws') as opened:
            self.assertEqual(api.launch_or_reuse_window(self.log, 3, 54345, window_info={'id': 'b', 'status': 1}), 'fake-ws')
            ws.assert_called_once_with(self.log, 12345)
            opened.assert_not_called()

    def test_stale_port_reopens(self):
        with patch.object(api, 'get_debug_ports', return_value={'b': 12345}), patch.object(api, 'get_ws_from_debug_port', return_value=None), patch.object(api, 'open_browser_and_get_ws', return_value='new-ws') as opened:
            self.assertEqual(api.launch_or_reuse_window(self.log, 3, 54345, window_info={'id': 'b', 'status': 1}), 'new-ws')
            opened.assert_called_once()

    def test_closed_window_opens_without_port_query(self):
        with patch.object(api, 'get_debug_ports') as ports, patch.object(api, 'open_browser_and_get_ws', return_value='new-ws'):
            self.assertEqual(api.launch_or_reuse_window(self.log, 3, 54345, window_info={'id': 'b', 'status': 0}), 'new-ws')
            ports.assert_not_called()

    def test_close_false_and_arrange_error(self):
        with patch.object(requests, 'post', return_value=response({'success': False})):
            self.assertFalse(api.close_bitbrowser_window(self.log, 54345, 'b'))
            with self.assertRaisesRegex(RuntimeError, '窗口排列失败'):
                api.arrange_bitbrowser_windows(self.log, 54345, {})

    def test_ws_error(self):
        with patch.object(requests, 'get', side_effect=ValueError()):
            self.assertIsNone(api.get_ws_from_debug_port(self.log, 12345))

    def test_rate_limit_retry_only_once(self):
        operation = Mock(side_effect=[RuntimeError('rate limit'), 'ok'])
        with patch.object(api.time, 'sleep') as sleep:
            self.assertEqual(api.rate_limited(operation)(), 'ok')
            sleep.assert_called_once_with(0.2)
            self.assertEqual(api._rate_limiter.acquire.call_count, 1)

    def test_limiter_exhaustion_timeout_and_reset(self):
        clock = [100.0]
        with patch.object(api.time, 'time', side_effect=lambda: clock[0]), patch.object(api.time, 'sleep', side_effect=lambda n: clock.__setitem__(0, clock[0] + n)):
            limiter = api.RateLimiter(1, 1.0)
            self.assertTrue(limiter.acquire())
            limiter.release()
            self.assertEqual(limiter.tokens, 0)
            self.assertFalse(limiter.acquire(timeout=0.02))
            clock[0] = 101.0
            self.assertTrue(limiter.acquire(timeout=0))

class InputTests(unittest.TestCase):
    def test_input_branches(self):
        with patch.object(tools, '_type_like_human') as typed, patch.object(tools, '_paste_like_human') as pasted:
            tools.human_type(None, 'ab')
            pasted.assert_called_once()
            tools.human_type(None, 'a')
            tools.human_type(None, 'ab', force_typing=True)
            self.assertEqual(typed.call_count, 2)

    def test_speed_units_and_backspace_branch(self):
        actions = Mock()
        with patch.object(tools, 'Actions', return_value=actions), patch.object(tools, 'human_sleep'), patch.object(tools, '_sleep_with_stop') as sleep, patch.object(tools.random, 'uniform', return_value=0.3) as uniform, patch.object(tools.random, 'random', return_value=0.01):
            tools._type_like_human(None, '字', '100-200')
            uniform.assert_called_with(0.3, 0.6)
            self.assertEqual(actions.type.call_count, 2)
            actions.key_down.assert_called_once_with('Backspace')
            self.assertEqual(sleep.call_count, 2)

    def test_clipboard_is_fake_and_select_all_precedes_paste(self):
        actions = Mock()
        with patch.object(tools, 'Actions', return_value=actions), patch.object(clipboard, 'copy') as copy, patch.object(tools, 'human_sleep'):
            tools._paste_like_human(None, 'synthetic')
            copy.assert_called_once_with('synthetic')
            self.assertEqual([c.args for c in actions.type.call_args_list], [('a',), ('v',)])

    def test_stop_prevents_clipboard_write(self):
        with patch.object(clipboard, 'copy') as copy:
            with self.assertRaises(errors.RpaError) as cm:
                tools._paste_like_human(None, 'text', stop_check=lambda: True)
            self.assertEqual(cm.exception.error_type, RPA_ERROR_CANCELLED)
            copy.assert_not_called()

    def test_retry_condition_and_cancel(self):
        operation = Mock(side_effect=[False, True])
        with patch.object(tools, '_sleep_with_stop') as sleep:
            self.assertTrue(tools.retry_with_wait(condition_check=bool)(operation)())
            self.assertEqual(sleep.call_count, 1)
        operation = Mock(side_effect=errors.RpaError('cancel', RPA_ERROR_CANCELLED))
        with self.assertRaises(errors.RpaError):
            tools.retry_with_wait()(operation)()
        self.assertEqual(operation.call_count, 1)

    def test_parsers(self):
        self.assertEqual(tools.parse_target_seq('1, 2,,3'), [1, 2, 3])
        self.assertEqual(tools.parse_product_spec_string('p>>>红>>>大'), ('p', ['红', '大']))
        self.assertEqual(tools.parse_product_spec_int('p_1_3'), ('p', [0, 2]))
        with self.assertRaises(ValueError):
            tools.parse_product_spec_int('p_0')

    def test_original_regex_defect_is_preserved(self):
        # Evidence constant contains doubled slashes and an unclosed group.
        # Characterize the original defect; this is not a healthy-message pass.
        with self.assertRaises(errors.re.error):
            errors.sanitize_rpa_public_message('发布失败', RPA_ERROR_PUBLISH_FAILED)

    def test_status_classification(self):
        self.assertEqual(errors.classify_rpa_error(RuntimeError('操作超时')), RPA_ERROR_ELEMENT_NOT_FOUND)
        self.assertEqual(errors.classify_rpa_error(TimeoutError()), RPA_ERROR_TIMEOUT)
        self.assertEqual(callback_status_to_task_status('错误', 'cancelled'), '已取消')

class SessionTests(unittest.TestCase):


    def test_arrange_payload(self):
        with patch.object(session, 'arrange_bitbrowser_windows') as arrange:
            session.arrange_window_to_slot(None, 54345, 'b', dict(x=0, y=10, width=800, height=600))
            self.assertEqual(arrange.call_args.args[2], dict(type='box', startX=0, startY=10,
                             width=800, height=600, col=1, spaceX=0, spaceY=0, orderBy='asc', ids=['b']))

    def test_existing_tab_preserves_other_tabs(self):
        browser = Mock()
        page = browser.get_tab.return_value
        with patch.object(session, 'Chromium', return_value=browser):
            result = session.prepare_browser_page('fake', 'https://example.invalid', close_other_tabs=True, return_page_state=True)
        self.assertIs(result[1], page)
        self.assertEqual(result[2], {'created_new_tab': False, 'target_url_opened': False})
        browser.new_tab.assert_not_called()
        browser.close_tabs.assert_not_called()
        page.set.activate.assert_called_once()

    def test_missing_tab_created(self):
        browser = Mock()
        browser.get_tab.side_effect = RuntimeError('missing')
        browser.new_tab.return_value.url = 'https://example.invalid'
        with patch.object(session, 'Chromium', return_value=browser):
            result = session.prepare_browser_page('fake', 'https://example.invalid', return_page_state=True)
        self.assertEqual(result[2], {'created_new_tab': True, 'target_url_opened': True})

    def test_blank_latest_tab(self):
        browser = Mock(latest_tab=None)
        with patch.object(session, 'Chromium', return_value=browser):
            result = session.prepare_browser_page('fake', return_page_state=True)
        browser.new_tab.assert_called_once_with()
        self.assertTrue(result[2]['created_new_tab'])

    def test_disconnect_keeps_browser(self):
        driver1, driver2 = Mock(), Mock()
        browser = SimpleNamespace(_all_drivers={'a': [driver1]}, _driver=driver2, quit=Mock())
        session._disconnect_browser(browser)
        driver1._stop.assert_called_once()
        driver2._stop.assert_called_once()
        browser.quit.assert_not_called()

    def test_stop_monitor(self):
        stopped = threading.Event()
        browser = object()
        with patch.object(session, '_disconnect_browser', side_effect=lambda b: stopped.set()) as disconnect:
            monitor = session.BrowserStopMonitor(browser, stop_check=lambda: True).start()
            try:
                self.assertTrue(stopped.wait(1))
                self.assertTrue(monitor.was_stopped)
                disconnect.assert_called_once_with(browser)
            finally:
                monitor.close()

    def test_timeout_late_cleanup(self):
        finished = threading.Event()
        cleanups = []
        def operation(cancel):
            cancel.wait(1)
            return 'late-resource'
        def cleanup(value):
            cleanups.append(value)
            if value == 'late-resource':
                finished.set()
        with self.assertRaises(TimeoutError):
            session._run_with_timeout(operation, 0.1, cancel_cleanup=cleanup)
        self.assertTrue(finished.wait(1))
        self.assertEqual(cleanups, [None, 'late-resource'])

    def test_operation_failure_propagates(self):
        with self.assertRaisesRegex(ValueError, 'synthetic'):
            session._run_with_timeout(Mock(side_effect=ValueError('synthetic')), 1)

    def test_navigation_filter(self):
        for url in ('about:blank', 'chrome://newtab/', 'data:text/html,test', 'chrome-error://error'):
            self.assertFalse(session._has_navigated_page(SimpleNamespace(url=url)))
        self.assertTrue(session._has_navigated_page(SimpleNamespace(url='https://example.invalid')))

class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.page = Mock(url='about:blank')
        self.page.run_js.return_value = dict(iwidth=800, iheight=600, owidth=800, oheight=600)
        self.browser = Mock()
        self.monitor = Mock(was_stopped=False)
        self.monitor.start.return_value = self.monitor
        self.attach = self.enterContext(patch.object(session, 'prepare_browser_page',
            return_value=(self.browser, self.page, {})))
        self.enterContext(patch.object(session, 'BrowserStopMonitor', return_value=self.monitor))
        self.after = self.enterContext(patch.object(session, 'set_window_state'))
        self.args = dict(seq=4, ws_url='fake', window_index=1, total=1, api_port=54345,
            typing_speed='fast', after_action='保持不变', bitbrowser_id='b', target_url='https://example.invalid',
            execute_function=Mock(return_value={'status': 'success'}), sys_logger=Mock())

    def test_navigation_then_callback_and_after_action(self):
        result = session.run_rpa_on_window(**self.args, task_config={'synthetic': True})
        self.assertEqual(result, {'seq': 4, 'status': 'success'})
        self.page.get.assert_called_once_with('https://example.invalid', retry=3, interval=3, timeout=8)
        self.args['execute_function'].assert_called_once_with(self.page, seq=4, task_config={'synthetic': True})
        self.after.assert_called_once()
        self.monitor.close.assert_called_once()
        self.browser.quit.assert_not_called()

    def test_new_tab_skips_duplicate_navigation(self):
        self.attach.return_value = (self.browser, self.page, {'target_url_opened': True})
        session.run_rpa_on_window(**self.args)
        self.page.get.assert_not_called()

    def test_callback_failure_skips_after_action(self):
        self.args['execute_function'].return_value = {'status': 'failed', 'error': 'synthetic'}
        self.assertEqual(session.run_rpa_on_window(**self.args)['status'], 'failed')
        self.after.assert_not_called()

    def test_navigation_abort_reconnects_once(self):
        second = Mock(url='about:blank')
        self.page.get.side_effect = RuntimeError('net::ERR_ABORTED')
        self.attach.side_effect = [(self.browser, self.page), (Mock(), second, {'target_url_opened': True})]
        with patch.object(session, 'launch_or_reuse_window_cancellable', return_value='fake-new') as reopen:
            self.assertEqual(session.run_rpa_on_window(**self.args)['status'], 'success')
            reopen.assert_called_once()
        self.assertEqual(self.attach.call_count, 2)
        self.assertEqual(self.monitor.close.call_count, 2)

    def test_stop_overrides_transport_error(self):
        self.args['stop_check'] = lambda: True
        self.page.get.side_effect = RuntimeError('connection broken')
        result = session.run_rpa_on_window(**self.args)
        self.assertEqual((result['status'], result['error_type']), ('cancelled', RPA_ERROR_CANCELLED))
        self.after.assert_not_called()

    def test_setup_timeout_keeps_type(self):
        self.attach.side_effect = TimeoutError('synthetic')
        result = session.run_rpa_on_window(**self.args)
        self.assertEqual(result['error_type'], RPA_ERROR_TIMEOUT)

class InteractionTests(unittest.TestCase):
    def engine(self):
        page = Mock()
        page.rect.viewport_size_with_scrollbar = (800, 600)
        engine = interaction.RpaInteractionEngine(page, sleep_callback=Mock())
        return engine, page

    def test_obstruction_after_movement_never_clicks(self):
        engine, page = self.engine()
        element = Mock()
        with patch.object(engine, '_resolve_target', return_value=element), \
             patch.object(engine, '_scroll_point_into_safe_area', return_value=True), \
             patch.object(engine, '_find_hittable_point', return_value={'x': 100, 'y': 100}), \
             patch.object(engine, 'point_hits_element', return_value={'ok': False}), \
             patch.object(mouse.SafeHumanMouse, 'move_to_point') as move:
            self.assertFalse(engine.interact(element))
            self.assertEqual(move.call_count, 3)
            page.actions.click.assert_not_called()

    def test_modal_existing_hit_skips_scroll_and_checks_business_result(self):
        engine, page = self.engine()
        element = Mock()
        condition = Mock(side_effect=[False, True])
        with patch.object(engine, '_resolve_target', return_value=element), \
             patch.object(engine, '_scroll_point_into_safe_area') as scroll, \
             patch.object(engine, '_find_hittable_point', return_value={'x': 0, 'y': 8}), \
             patch.object(engine, 'point_hits_element', return_value={'ok': True}), \
             patch.object(mouse.SafeHumanMouse, 'move_to_point'):
            self.assertTrue(engine.interact(element, interaction_mode='modal', postcondition=condition))
            scroll.assert_not_called()
            self.assertEqual(page.actions.click.call_count, 2)

    def test_cancel_precedes_page_operations(self):
        engine, page = self.engine()
        engine.stop_check = lambda: True
        with self.assertRaisesRegex(RuntimeError, '取消'):
            engine.interact(Mock())
        self.assertEqual(page.mock_calls, [])

    def test_propagated_exception_is_not_retried(self):
        engine, page = self.engine()
        engine.propagate_exceptions = (ValueError,)
        with patch.object(engine, '_resolve_target', side_effect=ValueError('sentinel')) as resolve:
            with self.assertRaisesRegex(ValueError, 'sentinel'):
                engine.interact(Mock())
            resolve.assert_called_once()

    def test_hover_never_clicks_or_evaluates_postcondition(self):
        engine, page = self.engine()
        condition = Mock()
        with patch.object(engine, '_resolve_target', return_value=Mock()), \
             patch.object(engine, '_find_hittable_point', return_value={'x': 10, 'y': 20}), \
             patch.object(engine, 'point_hits_element', return_value={'ok': True}), \
             patch.object(mouse.SafeHumanMouse, 'move_to_point') as move:
            self.assertTrue(engine.interact(Mock(), interaction_mode='hover_target', click=False, postcondition=condition))
            self.assertEqual(move.call_args.kwargs['motion_mode'], 'direct')
            page.actions.click.assert_not_called()
            condition.assert_not_called()

    def test_collapsed_bounds_restore_original_scope(self):
        engine, page = self.engine()
        base = dict(left=10, top=10, right=300, bottom=400)
        element = Mock()
        element.run_js.return_value = dict(left=50, top=50, right=52, bottom=400, baseBounds=base, blockers=['fixed'], scoped=True)
        actual = engine._safe_bounds(element)
        self.assertTrue(actual['boundsRecovered'])
        self.assertEqual(actual['right'], 300)
        self.assertEqual(actual['blockers'], ['fixed'])

    def test_small_visible_sliver_requires_scroll(self):
        metrics = dict(left=99, top=20, width=100, height=50)
        visible = interaction.RpaInteractionEngine._visible_intersection(metrics, (0, 0, 100, 100))
        self.assertFalse(visible['sufficient'])
        axis, positive, distance = interaction.RpaInteractionEngine._visible_scroll_adjustment(metrics, visible, (0, 0, 100, 100))
        self.assertEqual((axis, positive), ('horizontal', True))
        self.assertGreater(distance, 20)

    def test_top_anchor_does_not_scan_unrelated_regions(self):
        engine, page = self.engine()
        element = Mock()
        with patch.object(engine, '_preferred_point', return_value=(10, 20)), \
             patch.object(engine, 'point_hits_element', return_value={'ok': False}) as hit:
            self.assertIsNone(engine._find_hittable_point(element, point_policy='top_center', avoid_hit_selector=''))
            self.assertEqual(hit.call_count, 6)
            element.run_js.assert_not_called()

    def test_direct_move_reaches_exact_target(self):
        page = Mock()
        page.run_js.return_value = dict(x=0, y=0)
        with patch.object(mouse, 'human_sleep'):
            mouse.SafeHumanMouse.move_to_point(page, 120, 80, motion_mode='direct', duration=.2)
        page.actions.move_to.assert_called_once_with((120., 80.), duration=.2)
        self.assertEqual(page.run_js.call_args.args[1:], (120., 80.))

    def test_humanized_move_finishes_at_exact_target(self):
        page = Mock()
        page.run_js.return_value = dict(x=0, y=0)
        with patch.object(mouse, 'human_sleep'):
            mouse.SafeHumanMouse.move_to_point(page, 500, 300)
        self.assertEqual(page.actions.move_to.call_args.args, ((500., 300.),))
        self.assertGreater(page.actions.move_to.call_count, 8)
        self.assertLessEqual(page.actions.move_to.call_count, 33)

    def test_outside_viewport_rejected_before_moving(self):
        page, element = Mock(), Mock()
        page.rect.viewport_size_with_scrollbar = (800, 600)
        element.rect.viewport_location = (900, 900)
        element.rect.size = (50, 50)
        with self.assertRaises(ValueError):
            mouse.SafeHumanMouse.move_inside_element(page, element)
        page.actions.move_to.assert_not_called()

class XhsFlowTests(unittest.TestCase):
    def make(self, **config):
        return xhs.XhsRpa(Mock(), seq=4, task_config=config, sys_logger=Mock(), screenshot_mgr=Mock())

    def test_fill_only_never_submits_or_runs_post_publish(self):
        app = self.make(执行类型='定时执行', 发布时间='2026-10-13 09:00:00')
        app.prepare_note = Mock()
        app.set_scheduled_publish_time = Mock()
        app._publish = Mock(side_effect=denied)
        app.click_publish_button = Mock(side_effect=denied)
        app._post_publish_behavior = Mock(side_effect=denied)
        app._click_publish_and_upload = Mock(side_effect=denied)
        self.assertTrue(app.exec_fill_only())
        app.prepare_note.assert_called_once()
        app.set_scheduled_publish_time.assert_called_once()
        app._publish.assert_not_called()
        self.assertNotIn('状态', app.task_config)

    def test_publish_requires_receipt(self):
        app = self.make(执行类型='立即执行')
        app.click_publish_button = Mock()
        app._wait_publish_result = Mock(return_value=False)
        with self.assertRaises(tools.RpaError) as caught:
            app._publish()
        self.assertEqual(caught.exception.error_type, RPA_ERROR_PUBLISH_FAILED)
        app.click_publish_button.assert_called_once_with('发布')

    def test_schedule_sets_time_before_submit(self):
        app = self.make(执行类型='定时执行', 发布时间='2026-10-13 09:00:00')
        calls = []
        app.set_scheduled_publish_time = lambda: calls.append('time')
        app.click_publish_button = lambda name: calls.append(name)
        app._wait_publish_result = Mock(return_value=True)
        self.assertTrue(app._publish())
        self.assertEqual(calls, ['time', '定时发布'])

    def test_disabled_or_busy_submit_never_clicks(self):
        for attribute in ('submit-disabled', 'submit-loading'):
            with self.subTest(attribute=attribute):
                app = self.make()
                host = Mock()
                host.attr.side_effect = lambda name: 'true' if name == attribute else ''
                app._reset_interaction_context = Mock()
                app._debug_find_element = Mock(return_value=host)
                app._click_publish_button_in_shadow = Mock()
                with self.assertRaises(RuntimeError):
                    app.click_publish_button('发布')
                app._click_publish_button_in_shadow.assert_not_called()

    def test_schedule_truncates_seconds_and_focuses_after_click_failure(self):
        app = self.make(发布时间='2026-10-13 09:00:45')
        app._reset_interaction_context = Mock()
        app._debug_find_element = Mock(side_effect=[None, Mock()])
        field = Mock()
        app._find_visible_from_selectors = Mock(return_value=field)
        app.safe_scroll_and_click = Mock(side_effect=[True, False])
        app.set_scheduled_publish_time()
        field.focus.assert_called_once()
        self.assertEqual(app.page.actions.type.call_args_list[-1].args, ('2026-10-13 09:00',))
        app.page.actions.key_up.assert_called_once_with('CTRL')

    def test_original_disabled_and_already_enabled(self):
        for classes, expected in [('disabled unchecked', False), ('checked', True)]:
            app = self.make()
            app._find_visible_from_selectors = Mock(return_value=Mock())
            switch = Mock()
            switch.attr.return_value = classes
            app._debug_find_child_element = Mock(return_value=switch)
            app.safe_scroll_and_click = Mock()
            self.assertEqual(app.enable_original_declaration(), expected)
            app.safe_scroll_and_click.assert_not_called()

    def test_original_declaration_does_not_swallow_stop(self):
        app = self.make()
        app._find_visible_from_selectors = Mock(side_effect=tools.RpaError('stop', error_type=RPA_ERROR_CANCELLED))
        with self.assertRaises(tools.RpaError):
            app.enable_original_declaration()
        app.screenshot_mgr.capture.assert_not_called()

    def test_product_style_removed_after_search_failure(self):
        app = self.make(商品='123')
        app._reset_interaction_context = Mock()
        app._find_visible_from_selectors = Mock(return_value=Mock())
        app.safe_scroll_and_click = Mock(return_value=True)
        app._sleep_with_stop = Mock()
        app._debug_find_element = Mock(side_effect=RuntimeError('missing modal'))
        with self.assertRaises(RuntimeError):
            app.handle_product_spec_selection()
        self.assertEqual(app.page.run_js.call_count, 2)
        self.assertIn('styleTag.remove()', app.page.run_js.call_args.args[0])

    def test_optional_post_publish_errors_do_not_fail_task_but_stop_does(self):
        app = self.make()
        app._sleep_with_stop = Mock()
        app._find_visible_from_selectors = Mock(side_effect=RuntimeError('missing'))
        self.assertIsNone(app._post_publish_behavior())
        app._find_visible_from_selectors.side_effect = tools.RpaError('stop', error_type=RPA_ERROR_CANCELLED)
        with self.assertRaises(tools.RpaError):
            app._post_publish_behavior()

    def test_exec_order_and_video_cover(self):
        for note_type in ('图文', '视频'):
            app = self.make(笔记类型=note_type, 执行类型='立即执行')
            events = []
            names = ['_url_check_login_status', '_wait_for_page_load_push', '_inject_trackers',
                     '_click_publish_and_upload', '_retract_sidebar', '_upload_images_video',
                     '_upload_cover_video', '_fill_title', '_fill_content_and_topics',
                     '_enable_original_declaration', '_select_content_declaration',
                     '_select_location', '_select_group_chat', '_handle_product', '_publish',
                     '_post_publish_behavior']
            for name in names:
                setattr(app, name, Mock(side_effect=lambda *a, _name=name, **k: events.append(_name) or True))
            with patch.object(xhs, 'hide_xiaohongshu_mask'):
                self.assertTrue(app.exec_push())
            self.assertEqual('_upload_cover_video' in events, note_type == '视频')
            self.assertLess(events.index('_handle_product'), events.index('_publish'))
            self.assertLess(events.index('_publish'), events.index('_post_publish_behavior'))
            self.assertEqual(events[-1], '_click_publish_and_upload')

    def test_exec_stop_prevents_any_page_access(self):
        app = self.make(笔记类型='图文')
        app.stop_check = lambda: True
        app._url_check_login_status = Mock()
        with self.assertRaises(tools.RpaError):
            app.exec_push()
        app._url_check_login_status.assert_not_called()
        self.assertFalse(app.page.mock_calls)
