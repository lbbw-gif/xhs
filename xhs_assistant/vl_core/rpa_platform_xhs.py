"""Xiaohongshu publisher reconstructed from VL evidence; live web unverified.

Literal JavaScript/selectors are evidence data. Control flow is readable source.
See coverage.json for implemented definitions; no synthetic success stubs.
"""
import os
import random
import time
from socket import timeout
from .rpa_mouse_scroll import inject_persistent_cursor_dot, hide_xiaohongshu_mask, SafeHumanMouse
from .rpa_interaction import InteractionMode, MotionMode, PointPolicy, RpaInteractionEngine
from .rpa_platform_xhs_literals import LITERALS, CLASS_CONSTANTS
from .tools import (RpaError, RPA_ERROR_CANCELLED, RPA_ERROR_ELEMENT_NOT_FOUND,
                    RPA_ERROR_LOGIN_REQUIRED, RPA_ERROR_PUBLISH_FAILED, RPA_ERROR_UPLOAD_TIMEOUT,
                    format_playwright_error, human_type, retry_with_wait, process_image_paths,
                    parse_product_spec_string, parse_product_spec_int)


class _NullScreenshotManager:
    def capture(self, *args, **kwargs):
        pass


class XhsRpa:
    # Only inert class constants, not extracted executable code.
    locals().update(CLASS_CONSTANTS['XhsRpa'])

    def __init__(self, page, seq=None, task_config=None, typing_speed='50-60',
                 screenshot_mgr=None, sys_logger=None, stop_check=None, task_number=None,
                 task_total=None, rpa_timeout_config=None):
        self.page, self.seq = page, seq
        self.task_config = task_config or {}
        self.typing_speed = typing_speed
        self.screenshot_mgr = screenshot_mgr or _NullScreenshotManager()
        self.sys_logger, self.stop_check = sys_logger, stop_check
        self.task_number, self.task_total = task_number, task_total
        config = dict(rpa_timeout_config or {})
        self.file_picker_upload_timeout = max(1, int(config.get('file_picker_upload', self._DEFAULT_FILE_PICKER_UPLOAD_TIMEOUT)))
        self.material_upload_timeout = max(1, int(config.get('material_upload', self._DEFAULT_MATERIAL_UPLOAD_TIMEOUT)))
        self.video_cover_modal_close_timeout = max(1, int(config.get('video_cover_modal_close', self._DEFAULT_VIDEO_COVER_MODAL_CLOSE_TIMEOUT)))
        self._interaction_engine_instance = None
        self._upload_speed_context = None
        self._last_upload_summary = ''
        self._video_cover_pending_confirmation = False
        self.exec_type = self.task_config.get('执行类型')
        self.note_type = self.task_config.get('笔记类型')
        self.cover = self.task_config.get('封面')
        self.image_path = self.task_config.get('图片视频素材')
        self.note_title = self.task_config.get('标题')
        self.note_content = self.task_config.get('正文')
        self.note_topic = self.task_config.get('话题')
        self.user_ids = self.task_config.get('@用户')
        self.group_name = self.task_config.get('群聊')
        self.product_id_text = self.task_config.get('商品')
        self.original_declaration = self.task_config.get('原创声明')
        self.content_declaration = self.task_config.get('自主声明')
        self.self_shoot_location = self.task_config.get('自主拍摄地点')
        self.self_shoot_time = self.task_config.get('自主拍摄时间')
        self.location = self.task_config.get('地点')
        self.scheduled_time = self.task_config.get('发布时间')
        self.host_notify = self.task_config.get('_host_notify', lambda stage: None)

    def _user_log_prefix(self):
        number, total, seq = getattr(self, 'task_number', None), getattr(self, 'task_total', None), getattr(self, 'seq', '?')
        if number is not None and total is not None:
            return f'[任务 {number}/{total}｜窗口 {seq}]'
        return f'[窗口 {seq}]'

    def _log_info(self, message):
        self.host_notify(message)
        if self.sys_logger:
            self.sys_logger.info(f'{self._user_log_prefix()} {message}')

    def _log_warning(self, message):
        if self.sys_logger:
            self.sys_logger.warning(f'{self._user_log_prefix()} {message}')

    @staticmethod
    def _split_config_values(value):
        return [item.strip() for item in str(value or '').split(',') if item.strip()]

    def _material_summary(self):
        materials, covers = self._split_config_values(self.image_path), self._split_config_values(self.cover)
        paths = materials + covers
        directory = os.path.basename(os.path.dirname(paths[0].replace('/', os.sep))) if paths else ''
        if self.note_type == '图文':
            summary = f'图片 {len(paths)} 张'
        else:
            summary = f'视频 {len(materials)} 个'
            if covers:
                summary += f'｜封面 {len(covers)} 张'
        if directory:
            summary += f'｜目录：{directory}'
        return summary

    def _check_stop(self):
        if self.stop_check and self.stop_check():
            raise RpaError(f'窗口序号={self.seq} 任务被用户取消', error_type=RPA_ERROR_CANCELLED)

    def _sleep_with_stop(self, seconds, step=.2):
        end = time.monotonic() + max(0, seconds)
        while time.monotonic() < end:
            self._check_stop()
            time.sleep(min(step, max(0, end - time.monotonic())))

    def _wait_upload_paths_inputted(self, timeout=300):
        deadline = time.monotonic() + max(0, timeout)
        while getattr(self.page, '_upload_list', None):
            self._check_stop()
            if time.monotonic() >= deadline:
                raise RpaError(f'窗口序号={self.seq} 文件选择器读取上传路径超时', error_type=RPA_ERROR_UPLOAD_TIMEOUT)
            self._sleep_with_stop(.05, step=.05)

    def _wait_element_hidden_or_deleted(self, element, timeout=8., label='元素'):
        started = time.monotonic()
        deadline = started + max(0., float(timeout))
        while True:
            self._check_stop()
            try:
                alive = bool(element.states.is_alive)
                displayed = bool(element.states.is_displayed) if alive else False
            except RpaError:
                raise
            except Exception as exc:
                self.sys_logger.debug(f'{label}关闭状态检查异常: {exc}')
                return False
            if not alive or not displayed:
                self.sys_logger.debug(f'{label}已删除或隐藏: 耗时={time.monotonic() - started:.2f}s')
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.sys_logger.debug(f'{label}关闭等待超时')
                return False
            self._sleep_with_stop(min(.1, remaining), step=.05)

    def _press_key(self, key):
        parts = [part.strip().upper() for part in str(key).split('+') if part.strip()]
        if not parts:
            return
        for modifier in parts[:-1]:
            self.page.actions.key_down(modifier)
        self.page.actions.key_down(parts[-1])
        self.page.actions.key_up(parts[-1])
        for modifier in reversed(parts[:-1]):
            self.page.actions.key_up(modifier)

    def _reset_interaction_context(self, reason=''):
        self.sys_logger.debug(f'窗口序号={self.seq} 重置页面交互上下文：{reason}')
        try:
            self.page.actions.key_down('ESCAPE')
            self.page.actions.key_up('ESCAPE')
            self._sleep_with_stop(.2)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'ESC重置上下文失败: {exc}')
        try:
            result = self.page.run_js(LITERALS['XhsRpa._reset_interaction_context'][8])
            self.sys_logger.debug(f'页面焦点重置完成: {result}')
            self._sleep_with_stop(.3)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'页面焦点重置失败: {exc}')

    @staticmethod
    def _xpath_literal(text):
        if '"' not in text:
            return f'"{text}"'
        if "'" not in text:
            return f"'{text}'"
        return 'concat(' + ', \'"\', '.join(f'"{part}"' for part in text.split('"')) + ')'

    def _is_visible_element(self, element):
        try:
            if not element or not element.states.is_displayed or not element.states.has_rect:
                return False
            width, height = element.rect.size
            return width > 0 and height > 0
        except Exception:
            try:
                return bool(element.wait.displayed(timeout=.2) and element.states.has_rect)
            except Exception:
                return False

    @staticmethod
    def _element_has_focus(element):
        try:
            return bool(element.run_js('\n                return document.activeElement === this\n                    || this.contains(document.activeElement);\n            '))
        except Exception:
            return False

    def _replace_input_with_human_interaction(self, element, value, label, verify_timeout=3.):
        target = str(value or '').strip()
        if not self.safe_scroll_and_click(element, label=label, click_delay=.2, interaction_mode=InteractionMode.MODAL,
                                          postcondition=lambda: self._element_has_focus(element)):
            self.sys_logger.debug(f'{label}未能通过真实鼠标获得焦点')
            return False
        self._press_key('CTRL+A')
        self._press_key('BACKSPACE')
        human_type(self.page, target, delay=getattr(self, 'typing_speed', '180-220'), force_typing=False, stop_check=self.stop_check)
        deadline = time.monotonic() + max(0., float(verify_timeout))
        while True:
            self._check_stop()
            try:
                actual = str(element.property('value') or '').strip()
            except RpaError:
                raise
            except Exception as exc:
                self.sys_logger.debug(f'{label}读取输入值异常: {exc}')
                return False
            if actual == target:
                return True
            if time.monotonic() >= deadline:
                self.sys_logger.debug(f'{label}输入值校验失败: 期望={target!r}, 实际={actual!r}')
                return False
            self._sleep_with_stop(.1, step=.05)

    def _debug_find(self, owner, selector, timeout=None, label='元素', many=False):
        started = time.perf_counter()
        self.sys_logger.debug(f'{label}开始查找: timeout={timeout}, selector={selector}')
        try:
            finder = owner.eles if many else owner.ele
            result = finder(selector) if timeout is None else finder(selector, timeout=timeout)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'{label}查找异常: {exc}')
            raise
        self.sys_logger.debug(f'{label}查找结果: 耗时={time.perf_counter() - started:.2f}s, ' +
                              (f'候选数={len(result)}' if many else f'找到={bool(result)}'))
        return result

    def _debug_find_element(self, selector, timeout=None, label='元素'):
        return self._debug_find(self.page, selector, timeout=timeout, label=label)

    def _debug_find_elements(self, selector, timeout=None, label='元素列表'):
        return self._debug_find(self.page, selector, timeout=timeout, label=label, many=True)

    def _debug_find_child_element(self, parent, selector, timeout=None, label='子元素'):
        return self._debug_find(parent, selector, timeout=timeout, label=label)

    def _debug_find_child_elements(self, parent, selector, timeout=None, label='子元素列表'):
        return self._debug_find(parent, selector, timeout=timeout, label=label, many=True)

    def _find_visible_from_selectors(self, selectors, timeout=8, label='元素'):
        deadline = time.monotonic() + max(0, timeout)
        last_error, attempts = None, 0
        while True:
            attempts += 1
            self._check_stop()
            for selector in selectors:
                try:
                    elements = self.page.eles(selector, timeout=0)
                except RpaError:
                    raise
                except Exception as exc:
                    last_error = exc
                    continue
                for element in elements:
                    if self._is_visible_element(element):
                        self.sys_logger.debug(f'{label}定位成功: selector={selector}')
                        return element
            if time.monotonic() >= deadline:
                break
            self._sleep_with_stop(min(.2, max(0, deadline - time.monotonic())))
        if last_error:
            self.sys_logger.debug(f'{label}定位期间最后异常: {last_error}')
        raise RuntimeError(f'窗口序号={self.seq} {label}未找到，timeout={timeout}s, 轮次={attempts}, selectors={len(selectors)}')

    def _find_first_visible_from_selectors(self, selectors):
        for selector in selectors:
            try:
                for element in self.page.eles(selector, timeout=0):
                    if self._is_visible_element(element):
                        return element
            except RpaError:
                raise
            except Exception as exc:
                self.sys_logger.debug(f'可见元素即时查询失败: {selector} | {exc}')
        return None

    def _find_content_editor(self, timeout=3, label='正文输入框'):
        deadline = time.monotonic() + max(0., float(timeout))
        while True:
            self._check_stop()
            candidates = self.page.eles(self._CONTENT_EDITOR_SELECTOR, timeout=0)
            ranked, diagnostics = [], []
            for index, element in enumerate(candidates):
                if not self._is_visible_element(element):
                    diagnostics.append(dict(index=index, visible=False))
                    continue
                try:
                    state = element.run_js(LITERALS['XhsRpa._find_content_editor'][8])
                except Exception as exc:
                    diagnostics.append(dict(index=index, visible=True, inspectError=type(exc).__name__))
                    continue
                state = state if isinstance(state, dict) else {}
                state.update(index=index, visible=True)
                diagnostics.append(state)
                valid = (bool(state.get('connected')) and bool(state.get('editable')) and
                         str(state.get('ariaHidden') or '').lower() != 'true' and
                         state.get('display') != 'none' and state.get('visibility') != 'hidden' and
                         float(state.get('opacity') or 0) > .01 and state.get('pointerEvents') != 'none' and
                         float(state.get('width') or 0) > 2 and float(state.get('height') or 0) > 2)
                if not valid:
                    continue
                visible_area = float(state.get('visibleWidth') or 0) * float(state.get('visibleHeight') or 0)
                area = float(state.get('width') or 0) * float(state.get('height') or 0)
                hits = int(state.get('hitCount') or 0)
                ranked.append(((hits > 0, hits, visible_area, area, -index), element))
            if ranked:
                ranked.sort(key=lambda item: item[0], reverse=True)
                if self.sys_logger:
                    self.sys_logger.debug(f'{label}定位成功: 候选数={len(candidates)}, 可用数={len(ranked)}')
                return ranked[0][1]
            if time.monotonic() >= deadline:
                break
            self._sleep_with_stop(min(.2, max(0., deadline - time.monotonic())))
        if self.sys_logger:
            self.sys_logger.debug(f'{label}定位失败: 候选诊断={diagnostics}')
        raise RuntimeError(f'窗口序号={self.seq} {label}未找到可用编辑器')

    def _point_hits_element(self, element, x, y, avoid_hit_selector=''):
        return self._interaction_engine().point_hits_element(element, x, y, avoid_hit_selector)

    def _inspect_target_obstruction(self, element):
        try:
            result = element.run_js(LITERALS['XhsRpa._inspect_target_obstruction'][1])
            return result if isinstance(result, dict) else {}
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'检查目标遮挡来源失败: {exc}')
            return {}

    def _find_clear_title_point(self, title_input):
        try:
            left, top = map(float, title_input.rect.viewport_location)
            width, height = map(float, title_input.rect.size)
            y = top + height / 2
            checked = []
            for ratio in (.04, .1, .18, .3, .5, .7, .9):
                x = left + width * ratio
                hit = self._point_hits_element(title_input, x, y)
                if isinstance(hit, dict) and hit.get('ok'):
                    return x, y
                checked.append(dict(x=round(x, 1), y=round(y, 1), hit=hit))
            self.sys_logger.debug(f'标题框候选点全部被遮挡: {checked}')
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'查找标题框未遮挡点异常: {exc}')
        return None

    def _find_cover_preview_escape_point(self, title_input):
        try:
            result = title_input.run_js(LITERALS['XhsRpa._find_cover_preview_escape_point'][1])
            if isinstance(result, dict) and result.get('x') is not None and result.get('y') is not None:
                return float(result['x']), float(result['y'])
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'查找封面预览安全落点异常: {exc}')
        return None

    def _ensure_cursor_tracker(self):
        ready = self.page.run_js("\n            return Boolean(\n                window.__rpaMouseTrackerHandler\n                && document.getElementById('redMouseDot')\n            );\n        ")
        if not ready:
            self.sys_logger.debug('鼠标红点监听器缺失，重新注入')
            inject_persistent_cursor_dot(self.page)

    def _move_mouse_and_verify(self, target_x, target_y, tolerance=3.):
        try:
            self._ensure_cursor_tracker()
            SafeHumanMouse.move_to_point(self.page, target_x, target_y)
            state = self.page.run_js(LITERALS['XhsRpa._move_mouse_and_verify'][1])
            values = tuple(state.get(k) for k in ('mouseX', 'mouseY', 'dotX', 'dotY')) if isinstance(state, dict) else (None,) * 4
            if any(value is None for value in values):
                self.sys_logger.debug(f'鼠标或红点坐标不可用: {state}')
                return False
            return all(abs(float(value) - float(target)) <= tolerance
                       for value, target in zip(values, (target_x, target_y, target_x, target_y)))
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'鼠标移动或红点验证异常: {exc}')
            return False

    def _wait_recommend_cover_popover_gone(self, timeout=3., stable_time=.5):
        deadline, absent_since = time.monotonic() + max(0., timeout), None
        while time.monotonic() < deadline:
            self._check_stop()
            try:
                popovers = self.page.eles(self._RECOMMEND_COVER_POPOVER_SELECTOR, timeout=0)
                visible = any(self._is_visible_element(element) for element in popovers)
            except RpaError:
                raise
            except Exception as exc:
                self.sys_logger.debug(f'查询推荐封面浮层异常: {exc}')
                absent_since = None
                self._sleep_with_stop(.05, step=.05)
                continue
            now = time.monotonic()
            if visible:
                absent_since = None
            elif absent_since is None:
                absent_since = now
            elif now - absent_since >= max(0., stable_time):
                return True
            self._sleep_with_stop(.05, step=.05)
        return False

    def _dismiss_recommend_cover_popover(self, anchor):
        try:
            popovers = self.page.eles(self._RECOMMEND_COVER_POPOVER_SELECTOR, timeout=0)
            if not any(self._is_visible_element(element) for element in popovers):
                return True
            point = self._find_cover_preview_escape_point(anchor)
            if not point or not self._move_mouse_and_verify(*point):
                return False
            if not self._wait_recommend_cover_popover_gone(timeout=3, stable_time=.3):
                return False
            self.sys_logger.debug('视频封面居中前推荐封面浮层已稳定消失')
            return True
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'关闭推荐封面浮层异常: {exc}')
            return False

    def _click_video_title_input(self, title_input):
        current, reason = title_input, '未开始'
        for attempt in range(1, 4):
            self._check_stop()
            try:
                if attempt > 1:
                    current = self._debug_find_element(self._TITLE_INPUT_SELECTOR, timeout=3, label='视频标题输入框重定位')
                if not self._scroll_element_into_view(current, label='视频标题输入框'):
                    reason = '标题框滚动到可见区域失败'
                    continue
                point = self._find_clear_title_point(current) or self._find_cover_preview_escape_point(current)
                if not point:
                    reason = '未找到封面预览区域之外的安全点'
                    continue
                if not self._move_mouse_and_verify(*point):
                    reason = '鼠标或红点未准确到达安全点'
                    continue
                if not self._wait_recommend_cover_popover_gone():
                    reason = '推荐封面浮层未稳定消失'
                    continue
                current = self._debug_find_element(self._TITLE_INPUT_SELECTOR, timeout=3, label='浮层消失后标题输入框重定位')
                if not self.safe_scroll_and_click(current, label='视频标题输入框', click_delay=.2):
                    reason = '标题框通用滚动避让点击失败'
                    continue
                if current.run_js('return document.activeElement === this;'):
                    return True
                reason = '点击后标题框未获得焦点'
            except RpaError:
                raise
            except Exception as exc:
                reason = f'{type(exc).__name__}: {exc}'
            self.sys_logger.debug(f'视频标题点击闭环重试: 尝试={attempt}/3, 原因={reason}')
        self.sys_logger.debug(f'视频标题点击闭环失败: {reason}')
        return False

    def _scroll_element_into_view(self, element, label='元素', center=False):
        return self._interaction_engine().prepare(element, label=label, point_policy=PointPolicy.ELEMENT_CENTER,
                                                  placement='safe_center' if center else 'visible')

    def _interaction_engine(self):
        engine = getattr(self, '_interaction_engine_instance', None)
        if engine is None or engine.page is not self.page:
            engine = RpaInteractionEngine(self.page, logger=self.sys_logger, stop_check=self._check_stop,
                sleep_callback=self._sleep_with_stop, fixed_blocker_selectors=('xhs-publish-btn',),
                modal_scope_selector='.d-modal, .d-modal-mask, .cover-modal, .multi-goods-selector-modal, .c-variant-select-modal, [role="dialog"], dialog, [aria-modal="true"]',
                propagate_exceptions=(RpaError,), sequence=self.seq)
            self._interaction_engine_instance = engine
        return engine

    def safe_scroll_and_click(self, element, label='元素', click_delay=.2, click=True,
                              avoid_hit_selector='', scan_hittable_area=None, interaction_mode=InteractionMode.NORMAL,
                              motion_mode=None, point_policy=None, hit_test_first=None, hit_target=None,
                              element_getter=None, postcondition=None):
        try:
            return self._interaction_engine().interact(element, label=label, click_delay=click_delay, click=click,
                interaction_mode=interaction_mode, motion_mode=motion_mode, point_policy=point_policy,
                avoid_hit_selector=avoid_hit_selector, scan_hittable_area=scan_hittable_area, hit_test_first=hit_test_first,
                hit_target=hit_target, element_getter=element_getter, postcondition=postcondition)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'{label} 通用交互异常: {exc}')
            return False

    def _find_visible_dropdown_option(self, option_text, timeout=8):
        literal = self._xpath_literal(option_text)
        selectors = [LITERALS['XhsRpa._find_visible_dropdown_option'][1] + literal + ')]',
            'xpath://div[contains(@class, "d-popover") and contains(@class, "d-dropdown") and not(contains(@style, "display: none"))]//*[contains(normalize-space(.), ' + literal + ')]/ancestor::div[contains(@class, "d-option-name")][1]',
            'xpath://div[contains(@class, "d-option-name") and contains(normalize-space(.), ' + literal + ')]']
        return self._find_visible_from_selectors(selectors, timeout, f'下拉选项: {option_text}')

    def _find_visible_dropdown_item(self, selectors, timeout=8, label='下拉选项'):
        return self._find_visible_from_selectors(selectors, timeout, label)

    def _find_visible_autocomplete_option(self, option_text, timeout=8):
        base = 'xpath://div[contains(@class, "el-autocomplete__popper") and not(contains(@style, "display: none")) and not(@aria-hidden="true")]'
        selectors = []
        if option_text:
            selectors.append(base + '//li[@role="option" and contains(normalize-space(.), ' + self._xpath_literal(option_text) + ')]')
        selectors.append(base + '//li[@role="option"]')
        return self._find_visible_from_selectors(selectors, timeout, f'自动补全候选: {option_text}' if option_text else '自动补全候选')

    def _move_editor_caret_to_end(self, editor):
        editor.focus()
        self._sleep_with_stop(.08, step=.04)
        events = (
            dict(type='rawKeyDown', key='Control', code='ControlLeft', windowsVirtualKeyCode=17, modifiers=2, location=1),
            dict(type='rawKeyDown', key='End', code='End', windowsVirtualKeyCode=35, modifiers=2, location=0),
            dict(type='keyUp', key='End', code='End', windowsVirtualKeyCode=35, modifiers=2, location=0),
            dict(type='keyUp', key='Control', code='ControlLeft', windowsVirtualKeyCode=17, modifiers=0, location=1))
        for event in events:
            self.page.run_cdp('Input.dispatchKeyEvent', **event)
            self._sleep_with_stop(.035, step=.02)
        self._sleep_with_stop(.1, step=.05)
        result = editor.run_js(LITERALS['XhsRpa._move_editor_caret_to_end'][19])
        if not isinstance(result, dict) or not result.get('ok'):
            raise RuntimeError(f'Ctrl+End未将正文编辑器光标移动到末尾: {result}')
        self.sys_logger.debug(f'已通过真实Ctrl+End定位正文末尾: {result}')

    def _click_publish_button_in_shadow(self, host, button_name):
        root = host.shadow_root
        if not root:
            raise RuntimeError(f'窗口序号={self.seq} 未获取到{button_name}组件的shadow root')
        button = root.ele('css:button.ce-btn.bg-red', timeout=8)
        if not button:
            raise RuntimeError(f'窗口序号={self.seq} shadow root内未找到{button_name}按钮')
        actual = (button.text or '').strip()
        if actual != button_name:
            raise RuntimeError(f'窗口序号={self.seq} shadow按钮文本不匹配: 期望={button_name}, 实际={actual or "空"}')
        disabled, busy = str(button.attr('aria-disabled') or '').lower(), str(button.attr('aria-busy') or '').lower()
        if disabled == 'true' or busy == 'true' or not button.states.is_enabled:
            raise RuntimeError(f'窗口序号={self.seq} {button_name}按钮不可用或正在提交')
        if not self.safe_scroll_and_click(button, label=f'shadow_root内{button_name}按钮', click_delay=.2):
            raise RuntimeError(f'窗口序号={self.seq} {button_name}按钮点击失败')

    def _wait_publish_result(self, timeout=15):
        failures = ('禁止发笔记', '违反社区规范', '发布失败', '账号异常', '账号违规', '无法发布', '暂不能发布', '暂不支持发布', '操作失败')
        toasts = [
            'xpath://div[contains(@class, "d-toast-wrapper")]//span[contains(@class, "d-toast-description")]',
            'xpath://div[contains(@class, "d-toast-wrapper")]//*[contains(@class, "d-toast-content")]',
            'xpath://div[contains(@class, "d-toast-notice")]//span[contains(@class, "d-toast-description")]']
        successes = [
            'xpath://div[contains(@class, "success-page")]//*[contains(@class, "success-title") and contains(normalize-space(.), "发布成功")]',
            'xpath://div[contains(@class, "success-content")]//*[contains(@class, "success-title") and contains(normalize-space(.), "发布成功")]',
            'xpath://div[contains(@class, "microapp-container")]//*[contains(@class, "success-title") and contains(normalize-space(.), "发布成功")]',
            'xpath://div[contains(@class, "success-page") and .//*[contains(normalize-space(.), "发布成功")]]',
            'xpath://div[contains(@class, "success-content") and .//*[contains(normalize-space(.), "发布成功")]]']
        deadline = time.time() + timeout
        seen_toast, seen_success = '', ''
        while time.time() < deadline:
            self._check_stop()
            element = self._find_first_visible_from_selectors(successes)
            text = (element.text or '').strip() if element else ''
            if text and text != seen_success:
                seen_success = text
                self.sys_logger.debug(f'检测到发布成功页: {text}')
            if text and '发布成功' in text:
                return True
            element = self._find_first_visible_from_selectors(toasts)
            text = (element.text or '').strip() if element else ''
            if text and text != seen_toast:
                seen_toast = text
                self.sys_logger.debug(f'检测到发布 toast: {text}')
            if text and any(keyword in text for keyword in failures):
                raise RuntimeError(f'发布失败提示: {text}')
            self._sleep_with_stop(.3)
        return False

    def url_check_login_status(self, check_login_url):
        try:
            self._sleep_with_stop(random.uniform(2.5, 3.5))
            if 'login' in self.page.url or check_login_url in self.page.url:
                # Original bare raise is intentional; caught below as login failure.
                raise
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'账号登录状态检查异常：{exc}')
            message = f'窗口序号={self.seq} 账号未登录,请先手动登录!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='账号未登录')
            raise RpaError(message, error_type=RPA_ERROR_LOGIN_REQUIRED)

    def _url_check_login_status(self, check_login_url):
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _check():
            return self.url_check_login_status(check_login_url=check_login_url)
        try:
            _check()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 多次重试后仍为未登录状态'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def wait_for_page_load_push(self):
        try:
            dropdown = self._debug_find_element('xpath://div[contains(@class,"btn-wrapper")][.//span[normalize-space()="发布笔记"]]', timeout=5, label='发布笔记入口')
            if not dropdown:
                raise RuntimeError('发布笔记入口未找到')
            self.sys_logger.debug('发布页加载成功！')
        except RpaError:
            raise
        except Exception as exc:
            message = f'窗口序号={self.seq} ' + format_playwright_error(exc, '发布页面')
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='发布页面加载失败')
            raise RuntimeError(message)

    def _wait_for_page_load_push(self):
        def _page_load():
            return self.wait_for_page_load_push()
        try:
            _page_load()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 页面加载失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def click_publish_and_upload(self, btn_text):
        try:
            dropdown = self._debug_find_element('xpath://div[contains(@class,"btn-wrapper")][.//span[normalize-space()="发布笔记"]]', timeout=3)
            if dropdown.states.is_enabled:
                if not self.safe_scroll_and_click(dropdown, label='发布笔记下拉按钮', click_delay=.9):
                    raise RuntimeError('【发布笔记】下拉按钮点击失败')
            else:
                raise Exception('【发布笔记】下拉按钮未可见')
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'点击【发布笔记】下拉按钮异常：{exc}')
            message = f'窗口序号={self.seq} 点击【发布笔记】下拉按钮异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='发布笔记按钮点击异常')
            raise RuntimeError(message)
        try:
            option = self._debug_find_element('xpath://div[contains(@class, "dropdownItem")]//div[contains(@class, "container") and .//span[normalize-space()="' + btn_text + '"]]', timeout=3)
            if option.states.is_enabled:
                if not self.safe_scroll_and_click(option, label=f'{btn_text}选项', click_delay=.9, interaction_mode=InteractionMode.TRANSIENT):
                    raise RuntimeError(f'【{btn_text}】选项点击失败')
            else:
                raise Exception(f'【{btn_text}】选项未可见')
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'点击【{btn_text}】选项异常：{exc}')
            message = f'窗口序号={self.seq} 点击【{btn_text}】选项异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='上传' + btn_text + '选项点击异常')
            raise RuntimeError(message)

    def _click_publish_and_upload(self, btn_text):
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _click():
            return self.click_publish_and_upload(btn_text=btn_text)
        try:
            _click()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 点击【{btn_text}】选项多次重试后仍失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def retract_sidebar(self):
        try:
            button = self._debug_find_element('xpath://div[contains(@class, "d-menu__footer")][.//span[normalize-space()="收起侧边栏"]]', timeout=3)
            if button.states.is_enabled:
                if not self.safe_scroll_and_click(button, label='收起侧边栏按钮', click_delay=.9):
                    raise RuntimeError('【收起侧边栏】按钮点击失败')
            else:
                raise Exception('【收起侧边栏】按钮未可见')
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'点击【收起侧边栏】按钮异常：{exc}')
            message = f'窗口序号={self.seq} 点击【收起侧边栏】按钮异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='收起侧边栏按钮点击异常')
            raise RuntimeError(message)

    def _retract_sidebar(self):
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _click():
            return self.retract_sidebar()
        try:
            _click()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 点击收起侧边栏多次重试后仍失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def _start_upload_speed_stats(self, file_paths):
        total, count = 0, 0
        for path in file_paths:
            try:
                if os.path.isfile(path):
                    total += os.path.getsize(path)
                    count += 1
            except OSError as exc:
                self.sys_logger.debug(f'读取上传素材大小失败，跳过统计: {path}, {exc}')
        self._upload_speed_context = dict(started_at=time.perf_counter(), total_bytes=total, file_count=count)
        self.sys_logger.debug(f'开始统计上传速度: 素材数={count}, 总大小={total / 1048576:.2f} MB')

    def _log_upload_speed_stats(self):
        context = self._upload_speed_context
        self._upload_speed_context = None
        if not isinstance(context, dict):
            return
        total, started = int(context.get('total_bytes') or 0), context.get('started_at')
        if total <= 0 or not isinstance(started, (int, float)):
            return
        elapsed = max(time.perf_counter() - started, .001)
        mb = total / 1048576
        speed = mb / elapsed
        self._last_upload_summary = f'{context.get("file_count", 0)} 个｜{mb:.2f} MB｜用时 {elapsed:.2f} 秒｜{speed:.2f} MB/s'
        self.sys_logger.debug(f'上传速度统计: {self._last_upload_summary} ({speed * 8:.2f} Mbps)')

    def upload_images_video(self, btn_text):
        path = self.image_path
        if not path:
            raise RuntimeError(f'❌ 窗口序号={self.seq} {btn_text}失败：素材路径（图片视频素材）未配置')
        try:
            button = self._debug_find_element('xpath://button[contains(@class, "upload-button")][.//span[normalize-space()="' + btn_text + '"]]', timeout=3)
            images = process_image_paths(path, seq=self.seq, sys_logger=self.sys_logger)
            if self.note_type == '图文' and self.cover:
                covers = process_image_paths(self.cover, seq=self.seq, sys_logger=self.sys_logger)
                if covers:
                    cover = covers[0]
                    if cover in images:
                        images.remove(cover)
                    images.insert(0, cover)
            self._start_upload_speed_stats(images)
            self.page.set.upload_files(images)
            if not self.safe_scroll_and_click(button, label=f'{btn_text}按钮', click_delay=.2):
                message = f'窗口序号={self.seq} 点击【{btn_text}】按钮失败'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action=btn_text + '按钮点击失败')
                raise RuntimeError(message)
            self._wait_upload_paths_inputted(timeout=self.file_picker_upload_timeout)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'{btn_text}异常：{exc}')
            message = f'窗口序号={self.seq} {btn_text}异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action=btn_text + '异常')
            raise RuntimeError(message)

    def wait_for_images_upload(self):
        path = self.image_path
        if not path:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 等待上传失败：图片路径（图片视频素材）未配置')
        try:
            try:
                preview = self._debug_find_element('xpath://div[contains(@class, "img-preview-area")]', timeout=15)
                if not preview.wait.displayed(timeout=2):
                    raise Exception('预览容器未可见')
            except RpaError:
                raise
            except Exception as exc:
                self.sys_logger.debug(f'图片预览容器未可见：{exc}')
                message = f'窗口序号={self.seq} 图片预览容器未可见'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='图片预览区域未可见')
                raise RuntimeError(message)
            images = process_image_paths(path, seq=self.seq, sys_logger=self.sys_logger, show_print=False)
            expected = len(images)
            if self.note_type == '图文' and self.cover:
                covers = process_image_paths(self.cover, seq=self.seq, sys_logger=self.sys_logger, show_print=False)
                if covers and covers[0] not in images:
                    expected += 1
            started = time.time()
            while time.time() - started < self.material_upload_timeout:
                self._check_stop()
                uploading = len(self.page.eles('xpath://div[contains(@class, "img-preview-area")]//div[contains(@class, "img-container")]//*[contains(@class, "mask") and contains(@class, "uploading")]', timeout=0))
                completed = len(self.page.eles('xpath://div[contains(@class, "img-preview-area")]//div[contains(@class, "img-container")]//*[contains(@class, "mask") and contains(@class, "hover-mask")]', timeout=0))
                if uploading == 0 and completed >= expected:
                    break
                self._sleep_with_stop(1)
            else:
                # Original values are initialized by the loop, not before it.
                message = f'窗口序号={self.seq} 图片上传超时：期望 {expected} 张，已完成 {completed} 张，上传中 {uploading} 张'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='图片上传超时')
                raise RpaError(message, error_type=RPA_ERROR_UPLOAD_TIMEOUT)
            if completed != expected:
                message = f'图片上传数量不一致：期望 {expected} 张，已完成 {completed} 张，上传中 {uploading} 张'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='图片上传数量不一致')
                raise RuntimeError(message)
            self.sys_logger.debug(f'成功上传并加载 {completed} 张图片')
            self._log_upload_speed_stats()
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'等待图片上传完成异常：{exc}')
            message = f'窗口序号={self.seq} 等待图片上传完成异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='等待图片上传完成异常')
            raise RuntimeError(message)

    def wait_for_video_upload(self):
        if not self.image_path:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 等待视频上传失败：视频路径（图片视频素材）未配置')
        try:
            started = time.time()
            while time.time() - started < self.material_upload_timeout:
                self._check_stop()
                uploading = len(self.page.eles('css:.cover-container .uploading', timeout=0))
                previews = len(self.page.eles('css:.cover-container .preview-new', timeout=0))
                if uploading == 0 and previews > 0:
                    break
                self._sleep_with_stop(1)
            else:
                raise RpaError('视频上传超时', error_type=RPA_ERROR_UPLOAD_TIMEOUT)
            self.sys_logger.debug('视频上传完成')
            self._log_upload_speed_stats()
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'等待视频上传完成超时或异常：{exc}')
            message = f'窗口序号={self.seq} 等待视频上传完成超时或异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='视频上传超时或异常')
            raise RpaError(message, error_type=RPA_ERROR_UPLOAD_TIMEOUT)

    def _upload_images_video(self, btn_text):
        try:
            self._last_upload_summary = ''
            self._log_info(f'上传素材：开始｜{btn_text}')
            self.upload_images_video(btn_text=btn_text)
            if self.note_type == '图文':
                self.wait_for_images_upload()
            else:
                self.wait_for_video_upload()
            self._log_info(f'上传素材：完成｜{self._last_upload_summary or btn_text}')
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 素材上传失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def _confirm_video_cover_modal(self, cover_modal_mask):
        if not cover_modal_mask:
            cover_modal_mask = self._debug_find_element(self._VIDEO_COVER_MODAL_SELECTOR, timeout=5, label='视频封面弹窗遮罩')
        button = self._debug_find_child_element(cover_modal_mask, self._VIDEO_COVER_CONFIRM_BUTTON_SELECTOR, label='视频封面完成按钮')
        if not self.safe_scroll_and_click(button, label='封面完成按钮', click_delay=.9, interaction_mode=InteractionMode.MODAL):
            message = f'窗口序号={self.seq} 点击封面完成按钮失败'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='完成按钮点击失败')
            raise RuntimeError(message)
        if not self._wait_element_hidden_or_deleted(cover_modal_mask, timeout=self.video_cover_modal_close_timeout, label='视频封面弹窗'):
            raise RuntimeError(f'窗口序号={self.seq} 视频封面弹窗关闭超时')
        self._sleep_with_stop(.2)
        self.sys_logger.debug('视频封面弹窗已关闭')

    def _open_video_cover_editor(self):
        card = self._find_visible_from_selectors([self._VIDEO_COVER_CARD_SELECTOR], timeout=8, label='视频封面卡片')
        if not self._dismiss_recommend_cover_popover(card):
            raise RuntimeError(f'窗口序号={self.seq} 视频封面滚动前关闭推荐浮层失败')
        if not self._scroll_element_into_view(card, label='视频封面卡片居中', center=True):
            raise RuntimeError(f'窗口序号={self.seq} 视频封面卡片滚动到视口中部失败')
        if not self.safe_scroll_and_click(card, label='视频封面卡片悬停', click=False):
            raise RuntimeError(f'窗口序号={self.seq} 视频封面卡片悬停失败')
        entry = self._find_visible_from_selectors([self._VIDEO_COVER_EDIT_TEXT_SELECTOR], timeout=3, label='编辑封面文字入口')
        if not self._click_video_cover_edit_text(entry):
            raise RuntimeError(f'窗口序号={self.seq} 编辑封面文字入口点击失败')
        return self._find_visible_from_selectors([self._VIDEO_COVER_MODAL_SELECTOR], timeout=5, label='视频封面弹窗')

    def _click_video_cover_edit_text(self, cover_entry):
        try:
            target = cover_entry.parent(timeout=0) or cover_entry
            return self.safe_scroll_and_click(cover_entry, label='编辑封面文字入口', click_delay=.9,
                interaction_mode=InteractionMode.HOVER_TARGET, motion_mode=MotionMode.DIRECT,
                point_policy=PointPolicy.ELEMENT_CENTER, scan_hittable_area=False, hit_target=target)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'编辑封面文字拟人点击异常: {exc}')
            return False

    def upload_cover_video(self):
        if not self.cover:
            self.sys_logger.debug('未配置封面，使用默认封面')
            return
        try:
            modal = self._find_first_visible_from_selectors([self._VIDEO_COVER_MODAL_SELECTOR])
            if modal and self._video_cover_pending_confirmation:
                self._confirm_video_cover_modal(modal)
                self._video_cover_pending_confirmation = False
                return
            if not modal:
                self._video_cover_pending_confirmation = False
                self._reset_interaction_context('设置视频封面')
                modal = self._open_video_cover_editor()
            button = self._find_visible_from_selectors([self._VIDEO_COVER_UPLOAD_BUTTON_SELECTOR], timeout=8, label='上传封面图片按钮')
            images = process_image_paths(self.cover, seq=self.seq, sys_logger=self.sys_logger)
            if len(images) == 0:
                message = f'窗口序号={self.seq} 视频封面路径无效，未找到图片'
                self.sys_logger.error(message)
                raise RuntimeError(message)
            cover = images[0]
            self.page.set.upload_files(cover)
            if not self.safe_scroll_and_click(button, label='上传封面图片按钮', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                message = f'窗口序号={self.seq} 点击上传封面图片按钮失败'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='上传封面图片按钮点击失败')
                raise RuntimeError(message)
            self._wait_upload_paths_inputted(timeout=self.file_picker_upload_timeout)
            self._video_cover_pending_confirmation = True
            self._confirm_video_cover_modal(modal)
            self._video_cover_pending_confirmation = False
            self.sys_logger.debug(f'视频封面上传完成: {cover}')
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'上传视频封面异常：{exc}')
            message = f'窗口序号={self.seq} 上传视频封面异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='视频封面上传异常')
            raise RuntimeError(message)

    def _upload_cover_video(self):
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _upload():
            return self.upload_cover_video()
        try:
            _upload()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 上传视频封面多次重试后仍失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def fill_title(self):
        title = self.note_title
        if not title:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 填写标题失败：标题未配置')
        self._reset_interaction_context('设置标题')
        self._log_info(f'填写标题：开始｜{str(title)[:40]}')
        try:
            title_input = self._debug_find_element(self._TITLE_INPUT_SELECTOR, label='标题输入框')
            if self.note_type == '视频':
                clicked = self._click_video_title_input(title_input)
            else:
                clicked = self.safe_scroll_and_click(title_input, label='标题输入框', click_delay=.5,
                                                     postcondition=lambda: self._element_has_focus(title_input))
            if not clicked:
                message = f'窗口序号={self.seq} 点击标题输入框失败'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='标题输入框点击失败')
                raise RuntimeError(message)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'标题输入框未可见: {exc}')
            message = f'窗口序号={self.seq} 标题输入框定位异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='标题输入框未可见')
            raise RuntimeError(message)
        human_type(self.page, title, delay=self.typing_speed, stop_check=self.stop_check)
        self._press_key('ESCAPE')
        self._log_info('填写标题：完成')

    def _fill_title(self):
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _fill():
            return self.fill_title()
        try:
            _fill()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 填写标题失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def fill_content(self):
        content = self.note_content
        if not content:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 填写正文失败：正文未配置')
        self._reset_interaction_context('设置正文')
        preview = str(content).replace('\n', ' ')[:50]
        self._log_info(f'填写正文：开始｜{preview}...')
        try:
            content_input = self._find_content_editor(timeout=3, label='正文输入框')
            if not self.safe_scroll_and_click(content_input, label='正文输入框', click_delay=.5,
                interaction_mode=InteractionMode.LARGE_EDITOR, postcondition=lambda: self._element_has_focus(content_input)):
                message = f'窗口序号={self.seq} 点击正文输入框失败'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='正文输入框点击失败')
                raise RuntimeError(message)
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'正文输入框未可见: {exc}')
            message = f'窗口序号={self.seq} 正文输入框定位异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='正文输入框未可见')
            raise RuntimeError(message)
        # Original body path uses human_type's default delay, unlike title.
        human_type(self.page, content, stop_check=self.stop_check)
        self._press_key('ESCAPE')
        self._sleep_with_stop(1)
        self._log_info('填写正文：完成')

    def add_at_users(self):
        if not self.user_ids:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 添加@用户失败：@用户未配置')
        users = list(dict.fromkeys(self._split_config_values(self.user_ids)))
        self._log_info(f'添加用户：开始｜{len(users)} 个｜' + '、'.join(f'@{u}' for u in users))
        successful, failed = 0, []
        try:
            content_input = self._find_content_editor(timeout=3, label='话题正文输入框')
            if not self.safe_scroll_and_click(content_input, label='@用户正文输入框', click_delay=.5,
                interaction_mode=InteractionMode.LARGE_EDITOR, postcondition=lambda: self._element_has_focus(content_input)):
                raise RuntimeError('@用户正文输入框点击失败')
            self._move_editor_caret_to_end(content_input)
            self._press_key('ENTER')
            self._press_key('ENTER')
            for i, user in enumerate(users):
                self.page.actions.type(f'@{user}')
                self._sleep_with_stop(1)
                try:
                    first_item = self._debug_find_element('xpath://div[contains(@class, "item") and contains(@class, "is-selected")]', timeout=3)
                    # Original does not compare candidate text or check its truthiness.
                    self._press_key('ENTER')
                    successful += 1
                except RpaError:
                    raise
                except Exception as exc:
                    failed.append(f'@{user}')
                    self.sys_logger.debug(f'@用户 @{user} 选择失败: {exc}')
                    self.sys_logger.error(f'窗口序号={self.seq} @用户 @{user} 选择失败!!!')
                    self.screenshot_mgr.capture(self.page, seq=self.seq, action=f'_at用户_{user}选择失败')
                if i < len(users) - 1:
                    self._press_key('SPACE')
                    self._sleep_with_stop(.1 + random.uniform(.1, .3))
            if successful == len(users):
                self._log_info(f'添加用户：完成｜{successful}/{len(users)}')
            else:
                self._log_warning(f'添加用户：部分完成｜{successful}/{len(users)}｜失败：' + '、'.join(failed))
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'添加@用户异常: {exc}')
            message = f'窗口序号={self.seq} 添加@用户异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='添加at用户异常')
            raise RuntimeError(message)

    def add_topics(self):
        if not self.note_topic:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 添加话题失败：话题未配置')
        topics = list(dict.fromkeys(self._split_config_values(self.note_topic)))
        self._log_info(f'添加话题：开始｜{len(topics)} 个｜' + '、'.join(f'#{t}' for t in topics))
        successful, failed = 0, []
        try:
            content_input = self._find_content_editor(timeout=3, label='话题正文输入框')
            if not self.safe_scroll_and_click(content_input, label='话题正文输入框', click_delay=.5,
                scan_hittable_area=True, interaction_mode=InteractionMode.LARGE_EDITOR,
                postcondition=lambda: self._element_has_focus(content_input)):
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='话题正文输入框不可点击')
                raise RpaError('话题正文输入框未找到真实可点击区域', error_type=RPA_ERROR_ELEMENT_NOT_FOUND)
            self._move_editor_caret_to_end(content_input)
            self._press_key('ENTER')
            for i, topic in enumerate(topics):
                self.page.actions.type(f'#{topic}')
                self._sleep_with_stop(1)
                try:
                    first_item = self._debug_find_element('xpath://div[@id="creator-editor-topic-container"]//div[contains(@class, "item")]', timeout=3)
                    self._press_key('ENTER')
                    successful += 1
                except RpaError:
                    raise
                except Exception as exc:
                    failed.append(f'#{topic}')
                    self.sys_logger.debug(f'话题 #{topic} 选择失败: {exc}')
                    self.sys_logger.error(f'窗口序号={self.seq} 话题 #{topic} 选择失败!!!')
                    self.screenshot_mgr.capture(self.page, seq=self.seq, action=f'_话题_{topic}选择失败')
                if i < len(topics) - 1:
                    self._press_key('SPACE')
                    self._sleep_with_stop(.1 + random.uniform(.1, .3))
            if successful == len(topics):
                self._log_info(f'添加话题：完成｜{successful}/{len(topics)}')
            else:
                self._log_warning(f'添加话题：部分完成｜{successful}/{len(topics)}｜失败：' + '、'.join(failed))
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'添加话题异常: {exc}')
            message = f'窗口序号={self.seq} 添加话题异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='添加话题异常')
            raise RuntimeError(message)

    def _fill_content_and_topics(self):
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _fill():
            return self.fill_content()
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _add_at():
            return self.add_at_users()
        @retry_with_wait(seq=self.seq, max_attempts=2, wait_time=6, sys_logger=self.sys_logger, stop_check=self.stop_check)
        def _add_topics():
            return self.add_topics()
        try:
            _fill()
            if self.user_ids:
                _add_at()
            if self.note_topic:
                _add_topics()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 填写正文失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def select_content_declaration(self):
        decl, location, shoot_time = self.content_declaration, self.self_shoot_location, self.self_shoot_time
        if not decl:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 添加内容声明失败：声明类型未配置')
        self._log_info(f'内容声明：开始｜{decl}')
        strings = LITERALS['XhsRpa.select_content_declaration']
        try:
            self._reset_interaction_context('选择内容声明')
            selectors = [
                'xpath://div[contains(@class, "d-select-placeholder") and contains(normalize-space(), "添加内容类型声明")]',
                'xpath://div[contains(@class, "d-select") and .//*[contains(normalize-space(), "添加内容类型声明")]]',
                'xpath://div[contains(@class, "d-select-wrapper") and contains(@class, "d-inline-block") and contains(@class, "custom-select-44") and contains(normalize-space(.), "添加内容类型声明")]']
            button = None
            for selector in selectors:
                try:
                    button = self._debug_find_element(selector, timeout=3)
                    if button:
                        break
                except RpaError:
                    raise
                except Exception as exc:
                    self.sys_logger.debug(f'内容声明按钮定位异常: {exc}')
            if not button or not self.safe_scroll_and_click(button, label='内容声明按钮', click_delay=.2):
                message = f'窗口序号={self.seq} 内容声明按钮定位失败!!!'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='内容声明按钮定位失败')
                raise RuntimeError(message)
            if decl in {'虚构演绎，仅供娱乐', '笔记含AI合成内容'}:
                option = self._find_visible_dropdown_option(decl)
                if not self.safe_scroll_and_click(option, label=f'内容声明选项: {decl}', click_delay=.2, interaction_mode=InteractionMode.TRANSIENT):
                    raise RuntimeError(f'内容声明选项点击失败: {decl}')
            elif decl in {'来源转载', '自主拍摄'}:
                option = self._find_visible_dropdown_option('内容来源声明')
                if not self.safe_scroll_and_click(option, label='内容来源声明选项', click_delay=.2, interaction_mode=InteractionMode.TRANSIENT):
                    raise RuntimeError('内容来源声明选项点击失败')
                self._sleep_with_stop(.5)
                style_id = 'submenu-fix-style-' + str(self.seq)
                injected = False
                viewport_width, _ = self.page.rect.viewport_size
                if viewport_width < 800:
                    self.page.run_js(strings[37] + style_id + strings[38] + style_id + strings[39])
                    injected = True
                    self._sleep_with_stop(1)
                sticky_id = 'submenu-sticky-style-' + str(self.seq)
                sticky_class = 'xhs-rpa-sticky-dropdown-' + str(self.seq)
                self.page.run_js(strings[46] + sticky_id + strings[47] + sticky_id + strings[48] + sticky_class + strings[49] + sticky_class + strings[50])
                try:
                    option = self._find_visible_dropdown_option(decl)
                    if not self.safe_scroll_and_click(option, label=f'内容声明子菜单选项: {decl}', click_delay=.2, interaction_mode=InteractionMode.TRANSIENT):
                        raise RuntimeError(f'窗口序号={self.seq} 子菜单选项点击失败: {decl}')
                finally:
                    self.page.run_js(strings[55] + sticky_class + strings[56] + sticky_class + strings[57] + sticky_id + strings[58])
                # Original small-window style cleanup is after the finally block.
                if injected:
                    self.page.run_js(strings[60] + style_id + strings[58])
                if decl == '自主拍摄':
                    try:
                        modal = self._debug_find_element(strings[62], timeout=10)
                        modal.wait.displayed(timeout=10)
                        if location:
                            input_box = self._debug_find_element('xpath://div[contains(@class, "self-shooting-contain")]//input[@placeholder="下拉选择地点"]', timeout=8, label='自主拍摄地点输入框')
                            if not self._replace_input_with_human_interaction(input_box, location, label='自主拍摄地点输入框'):
                                raise RuntimeError('自主拍摄地点输入失败')
                            candidate = self._find_visible_autocomplete_option(location, timeout=8)
                            if not self.safe_scroll_and_click(candidate, label=f'拍摄地点候选: {location}', click_delay=.2, interaction_mode=InteractionMode.TRANSIENT):
                                raise RuntimeError(f'拍摄地点候选点击失败: {location}')
                        if shoot_time:
                            input_box = self._debug_find_element('xpath://div[contains(@class, "self-shooting-contain")]//input[@placeholder="下拉选择日期"]', timeout=8, label='自主拍摄日期输入框')
                            input_box.run_js("this.closest('.d-datepicker-input-filter')?.classList.remove('hide');")
                            if not self._replace_input_with_human_interaction(input_box, shoot_time, label='自主拍摄日期输入框'):
                                raise RuntimeError('自主拍摄日期输入失败')
                        if not shoot_time and not location:
                            cancel = self._debug_find_element('xpath://div[contains(@class, "self-shooting-contain")]//div[contains(@class, "d-modal-footer")]//button[contains(normalize-space(.), "取消")]', timeout=5)
                            if not self.safe_scroll_and_click(cancel, label='自主拍摄取消按钮', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                                raise RuntimeError('自主拍摄取消按钮点击失败')
                            modal.wait.hidden(timeout=5)
                        else:
                            self._sleep_with_stop(.5)
                            confirm = self._debug_find_element('xpath://div[contains(@class, "self-shooting-contain")]//button[contains(@class, "d-button") and contains(normalize-space(.), "确认")]', timeout=5)
                            for _ in range(20):
                                if confirm.states.is_enabled:
                                    break
                                self._sleep_with_stop(.5)
                            else:
                                self.sys_logger.error('确认按钮长时间未启用，请检查地点/日期是否合法')
                            if not self.safe_scroll_and_click(confirm, label='自主拍摄确认按钮', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                                raise RuntimeError('自主拍摄确认按钮点击失败')
                    except RpaError:
                        raise
                    except Exception as exc:
                        self.sys_logger.debug(f'填写自拍信息失败: {exc}')
                        message = f'窗口序号={self.seq} 填写自拍信息失败'
                        self.sys_logger.error(message)
                        self.screenshot_mgr.capture(self.page, seq=self.seq, action='填写自拍信息失败')
                        raise RuntimeError(message)
            else:
                message = f'窗口序号={self.seq} 不支持的声明类型: {decl}'
                self.sys_logger.error(message)
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='不支持的声明类型')
                raise RuntimeError(message)
            self._log_info(f'内容声明：完成｜{decl}')
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'设置内容声明异常: {exc}')
            message = f'窗口序号={self.seq} 设置内容声明异常!!!'
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='设置内容声明异常')
            raise RuntimeError(message)

    def _select_content_declaration(self):
        def _select():
            return self.select_content_declaration()
        try:
            if self.content_declaration:
                _select()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 选择内容声明失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def _location_is_selected(self, loc):
        selected = self._find_first_visible_from_selectors([self._LOCATION_SELECTED_SELECTOR])
        if not selected:
            return False
        try:
            text = str(selected.text or '').strip()
        except Exception:
            return False
        return bool(text and loc.strip() in text)

    def _wait_location_selected(self, loc, timeout):
        deadline = time.monotonic() + max(0., float(timeout))
        while True:
            self._check_stop()
            if self._location_is_selected(loc):
                return True
            if time.monotonic() >= deadline:
                return False
            self._sleep_with_stop(min(.1, max(0., deadline - time.monotonic())))

    def _inject_location_dropdown_style(self, style_id):
        s = LITERALS['XhsRpa._inject_location_dropdown_style']
        self.page.run_js(s[1] + style_id + s[2] + style_id + s[3])
        self.sys_logger.debug('已注入地点下拉菜单居中样式')

    def _remove_location_dropdown_style(self, style_id):
        try:
            s = LITERALS['XhsRpa._remove_location_dropdown_style']
            self.page.run_js(s[1] + style_id + s[2])
            self.sys_logger.debug('已移除地点下拉菜单居中样式，恢复原样式')
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'清理地点下拉菜单样式失败: {exc}')

    def select_location(self):
        loc = self.location
        if not loc:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 添加地点失败：地点未配置')
        self._log_info(f'选择地点：开始｜{loc}')
        s = LITERALS['XhsRpa.select_location']
        selectors = [s[6] + self._xpath_literal(loc) + ')]', s[8]]
        reason, style_id = '地点候选未完成选择', 'location-submenu-fix-style-' + str(self.seq)
        try:
            for attempt in range(1, 3):
                try:
                    self._reset_interaction_context('选择地点' if attempt == 1 else '地点候选失效，重新搜索')
                    control = self._find_visible_from_selectors([
                        'xpath://div[contains(@class, "address-card-wrapper")]//div[contains(@class, "d-select-placeholder") and contains(normalize-space(.), "添加地点")]',
                        'xpath://div[contains(@class, "address-card-wrapper")]//div[contains(@class, "d-select-wrapper")]'], timeout=8, label='地点输入框')
                    if not self.safe_scroll_and_click(control, label='地点输入框', click_delay=.2):
                        raise RuntimeError('地点输入框点击失败')
                    input_box = self._find_visible_from_selectors([
                        'xpath://div[contains(@class, "address-card-wrapper")]//input[contains(@class, "d-text") or @type="text"]',
                        'xpath://input[(contains(@class, "d-text") or @type="text") and (contains(@placeholder, "地点") or contains(@placeholder, "搜索"))]'], timeout=5, label='地点搜索输入框')
                    input_box.input(loc, clear=True)
                    target = self._find_visible_dropdown_item(selectors, timeout=10, label=f'地点下拉选项: {loc}')
                    self._inject_location_dropdown_style(style_id)
                    self._sleep_with_stop(1)
                    target = self._find_visible_dropdown_item(selectors, timeout=5, label=f'居中后地点下拉选项: {loc}')
                    selected = self.safe_scroll_and_click(target, label=f'地点下拉选项: {loc}', click_delay=.2,
                        interaction_mode=InteractionMode.TRANSIENT, motion_mode=MotionMode.DIRECT,
                        element_getter=lambda: self._find_visible_dropdown_item(selectors, timeout=.6, label=f'地点下拉选项重定位: {loc}'),
                        postcondition=lambda: self._wait_location_selected(loc, timeout=2))
                    if selected and self._location_is_selected(loc):
                        self._log_info(f'选择地点：完成｜{loc}')
                        return True
                    reason = '点击后未出现目标地点回显'
                except RpaError:
                    raise
                except Exception as exc:
                    reason = str(exc)
                self.sys_logger.debug(f'地点选择闭环重试: 尝试={attempt}/2, 原因={reason}')
            raise RuntimeError(reason)
        except RpaError:
            raise
        except Exception as exc:
            message = f'窗口序号={self.seq} ' + format_playwright_error(exc, f'地点《{loc}》')
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='地点选择异常')
            raise RuntimeError(message)
        finally:
            self._remove_location_dropdown_style(style_id)

    def _select_location(self):
        def _select():
            return self.select_location()
        try:
            if self.location:
                _select()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 设置地点失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def select_group_chat(self):
        name = self.group_name
        if not name:
            raise RuntimeError(f'❌ 窗口序号={self.seq} 添加群聊失败：群聊未配置')
        self._log_info(f'选择群聊：开始｜{name}')
        try:
            self._reset_interaction_context('选择群聊')
            placeholders = [
                'xpath://div[contains(@class, "group-card-wrapper")]//div[contains(@class, "d-select-placeholder") and contains(normalize-space(.), "选择群聊")]',
                'xpath://div[contains(@class, "group-card-wrapper")]//div[contains(@class, "d-select-wrapper") and .//*[contains(normalize-space(.), "选择群聊")]]',
                'xpath://div[contains(@class, "publish-page-content-component-content")]//div[contains(@class, "d-select-wrapper") and .//*[contains(normalize-space(.), "选择群聊")]]']
            literal = self._xpath_literal(name)
            s = LITERALS['XhsRpa.select_group_chat']
            selectors = [s[8] + literal + ']]', s[10] + literal + ')]']
            selected = False
            for attempt in range(1, 3):
                placeholder = self._find_visible_from_selectors(placeholders, timeout=8, label='群聊输入框')
                if attempt > 1 and not self._scroll_element_into_view(placeholder, label='群聊输入框重新展开前避让发布区', center=True):
                    raise RuntimeError('群聊输入框无法移动到下拉安全展开区域')
                if not self.safe_scroll_and_click(placeholder, label='群聊输入框', click_delay=.2):
                    raise RuntimeError('群聊输入框点击失败')
                box = self._debug_find_element('xpath://div[contains(@class, "group-card-wrapper")]//input[contains(@class, "d-text")]')
                box.wait.displayed(timeout=8)
                box.input(name, clear=attempt > 1)
                option = self._find_visible_dropdown_item(selectors, timeout=10, label=f'群聊下拉选项: {name}')
                if self.safe_scroll_and_click(option, label=f'群聊下拉选项: {name}', click_delay=.2, interaction_mode=InteractionMode.TRANSIENT):
                    selected = True
                    break
                obstruction = self._inspect_target_obstruction(option)
                if attempt == 1 and obstruction.get('blockedByPublishButton'):
                    self._reset_interaction_context('群聊下拉被发布区遮挡，准备重新展开')
                    continue
                raise RuntimeError(f'群聊下拉选项点击失败: {name}')
            if not selected:
                raise RuntimeError(f'群聊下拉选项点击失败: {name}')
            self._log_info(f'选择群聊：完成｜{name}')
            try:
                description = self._debug_find_element('xpath://div[contains(@class, "group-card-wrapper")]//div[contains(@class, "d-select-description")]', timeout=2).text
                if name in description:
                    self.sys_logger.debug(f'群聊回显验证通过: {description}')
                else:
                    self.sys_logger.warning(f'群聊回显可能异常: {description}')
            except Exception as exc:
                self.sys_logger.debug(f'群聊回显验证原始异常: {exc}')
                self.sys_logger.warning('群聊已点击选择，回显验证未完成，继续后续流程')
        except RpaError:
            raise
        except Exception as exc:
            message = f'窗口序号={self.seq} ' + format_playwright_error(exc, f'群聊《{name}》')
            self.sys_logger.error(message)
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='群聊选择异常')
            raise RuntimeError(message)

    def _select_group_chat(self):
        def _select():
            return self.select_group_chat()
        try:
            if self.group_name:
                _select()
        except RpaError:
            raise
        except RuntimeError:
            message = f'窗口序号={self.seq} 关联群聊失败'
            self.sys_logger.error(message)
            raise RuntimeError(message)

    def handle_product_spec_selection(self):
        if not self.product_id_text:
            raise RuntimeError(f'窗口序号={self.seq} 添加商品失败：商品规格未配置')
        spec_str = self.product_id_text
        self._log_info(f'添加商品：开始｜{str(spec_str).strip()}')
        try:
            if '>>>' in spec_str:
                product_id, spec_text = parse_product_spec_string(spec_str)
                mode = 'name'
            else:
                product_id, spec_text = parse_product_spec_int(spec_str)
                mode = 'index'
        except ValueError as exc:
            raise RuntimeError(f'商品规格格式错误: {exc}')
        style_tag_id = None
        strings = LITERALS['XhsRpa.handle_product_spec_selection']
        try:
            self._reset_interaction_context('添加商品')
            add = self._find_visible_from_selectors(['xpath://div[contains(@class, "multi-good-select-empty-btn") and contains(normalize-space(.), "添加商品")]'], timeout=5, label='添加商品按钮')
            if not self.safe_scroll_and_click(add, label='添加商品按钮', click_delay=.2):
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='商品按钮点击失败')
                raise RuntimeError('添加商品按钮点击失败')
            style_tag_id = f'modal-fix-style-{self.seq}'
            self.page.run_js(strings[27] + style_tag_id + strings[28] + style_tag_id + strings[29])
            self._sleep_with_stop(1)
            self._debug_find_element('xpath://div[contains(@class, "multi-goods-selector-modal")]', timeout=15)
            search = self._debug_find_element('xpath://input[contains(@placeholder, "搜索商品ID")]')
            if not self._is_visible_element(search):
                raise RuntimeError('商品搜索框不可见')
            if not self.safe_scroll_and_click(search, label='商品搜索框', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                raise RuntimeError('商品搜索框点击失败')
            search.input(product_id, clear=True)
            self._sleep_with_stop(2)
            self._press_key('ENTER')
            loading = self._debug_find_element('xpath://div[contains(@class, "goods-list-loading")]')
            loading.wait.hidden(timeout=10)
            self._sleep_with_stop(1)
            card = self._debug_find_element(f'xpath://div[contains(@class, "good-card-container") and .//div[contains(@class, "sku-name") and @id="{product_id}"]]')
            card.wait.displayed(timeout=12)
            checkbox = self._debug_find_child_element(card, 'xpath:.//*[contains(concat(" ", normalize-space(@class), " "), " d-checkbox-simulator ")]', label='商品复选框')
            if self._is_visible_element(checkbox):
                target, label = checkbox, '商品复选框'
            else:
                target = self._debug_find_child_element(card, 'xpath:.//div[contains(@class, "d-checkbox") and contains(@class, "d-clickable")]', label='商品复选容器')
                label = '商品复选容器'
            if not self.safe_scroll_and_click(target, label=label, click_delay=.2, interaction_mode=InteractionMode.MODAL):
                raise RuntimeError('商品勾选失败')
            if spec_text:
                edit = self._debug_find_child_element(card, 'xpath:.//div[contains(@class, "sku-id")]//*[contains(@class, "edit-icon")]')
                if not self.safe_scroll_and_click(edit, label='商品规格编辑', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                    raise RuntimeError('商品规格编辑点击失败')
                self._debug_find_element('xpath://div[contains(@class, "c-variant-select-modal")]', timeout=10)
                label_selector = 'xpath://div[contains(@class, "c-variant-select-modal")]//div[contains(@class, "variant-list__label")]'
                group_selector = 'xpath://div[contains(@class, "c-variant-select-modal")]//span[contains(@class, "d-radio-group")]'
                self._debug_find_element(label_selector, timeout=10)
                self._debug_find_element(group_selector, timeout=10)
                labels = self._debug_find_elements(label_selector)
                groups = self._debug_find_elements(group_selector)
                if not labels or not groups:
                    raise RuntimeError('未找到商品规格分组')
                if mode == 'name':
                    match_count = min(len(labels), len(groups))
                    if len(spec_text) != match_count:
                        self.sys_logger.warning('商品规格数量与页面分组数量不同')
                    for index in range(match_count):
                        if index >= len(spec_text):
                            break
                        options = self._debug_find_child_elements(groups[index], 'xpath:.//div[contains(@class, "d-radio")]', label='规格组所有选项')
                        wanted = spec_text[index]
                        current_label_name = labels[index].text.strip()
                        target = None
                        for option in options:
                            name = self._debug_find_child_element(option, 'xpath:.//span[contains(@class, "d-radio-label")]', label='规格选项文本').text.strip()
                            if name == wanted:
                                target = option
                                break
                        if target is None:
                            for option in options:
                                name = self._debug_find_child_element(option, 'xpath:.//span[contains(@class, "d-radio-label")]', label='规格选项文本').text.strip()
                                if wanted in name or name in wanted:
                                    target = option
                                    break
                        if target is None:
                            option_names = [self._debug_find_child_element(option, 'xpath:.//span[contains(@class, "d-radio-label")]', label='规格可用选项文本').text.strip() for option in options]
                            raise RuntimeError(f'规格 {current_label_name} 找不到 {wanted}，可用规格: {option_names}')
                        target.wait.displayed(timeout=8)
                        simulator = self._debug_find_child_element(target, 'xpath:.//span[contains(@class, "d-radio-simulator")]')
                        if 'checked' in str(simulator.attr('class') or '').split():
                            continue
                        if not self.safe_scroll_and_click(target, label='规格选项', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                            raise RuntimeError('商品规格点击失败')
                else:
                    if len(spec_text) > len(groups):
                        raise RuntimeError('商品规格序号数量超过页面分组数量')
                    for index, selected_index in enumerate(spec_text):
                        options = self._debug_find_child_elements(groups[index], 'xpath:.//div[contains(@class, "d-radio") and contains(@class, "d-clickable")]', label='规格可点击选项')
                        if not options:
                            options = self._debug_find_child_elements(groups[index], 'xpath:.//span[contains(@class, "d-radio-label")]/ancestor::div[contains(@class, "d-radio")][1]', label='规格备选可点击选项')
                        if not options or selected_index < 0 or selected_index >= len(options):
                            raise RuntimeError('商品规格序号超出可选范围')
                        target = options[selected_index]
                        target.wait.displayed(timeout=8)
                        simulator = self._debug_find_child_element(target, 'xpath:.//span[contains(@class, "d-radio-simulator")]')
                        if 'checked' in str(simulator.attr('class') or '').split():
                            continue
                        if not self.safe_scroll_and_click(target, label='规格随机选项', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                            raise RuntimeError('商品规格点击失败')
                        self.sys_logger.debug(target.text.strip())
                confirm = self._debug_find_element('xpath://div[contains(@class, "c-variant-select-modal")]//button[contains(normalize-space(.), "确定")]', timeout=5)
                if not self.safe_scroll_and_click(confirm, label='规格确定按钮', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                    raise RuntimeError('规格确定按钮点击失败')
            save = self._debug_find_element('xpath://div[contains(@class, "multi-goods-selector-modal")]//button[contains(normalize-space(.), "保存")]', timeout=5)
            if not self.safe_scroll_and_click(save, label='商品保存按钮', click_delay=.2, interaction_mode=InteractionMode.MODAL):
                raise RuntimeError('商品保存按钮点击失败')
            self._log_info(f'添加商品：完成｜{spec_str}')
        except RpaError:
            raise
        except Exception as exc:
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='商品选择异常')
            raise RuntimeError(f'窗口序号={self.seq} ' + format_playwright_error(exc, '商品选择'))
        finally:
            if style_tag_id:
                try:
                    self.page.run_js(strings[155] + style_tag_id + strings[156])
                except Exception as exc:
                    self.sys_logger.debug(f'移除商品弹窗样式失败: {exc}')

    def _handle_product(self):
        def _handle():
            return self.handle_product_spec_selection()
        try:
            if self.product_id_text:
                _handle()
        except RpaError:
            raise
        except RuntimeError:
            raise RuntimeError(f'窗口序号={self.seq} 处理商品规格选择失败')

    def enable_original_declaration(self):
        self._log_info('原创声明：开始')
        switch_selector = 'xpath:.//*[contains(concat(" ", normalize-space(@class), " "), " d-switch-simulator ")]'
        try:
            try:
                wrapper = self._find_visible_from_selectors([
                    'xpath://div[contains(concat(" ", normalize-space(@class), " "), " custom-switch-wrapper ") and .//*[normalize-space()="原创声明"]]'
                ], timeout=3, label='原创声明控件')
            except RpaError:
                raise
            except Exception:
                self._log_info('原创声明：跳过｜页面未提供该设置')
                return False
            switch = self._debug_find_child_element(wrapper, switch_selector, timeout=2, label='原创声明开关')
            classes = set(str(switch.attr('class') or '').split())
            if 'disabled' in classes:
                self._log_warning('原创声明：跳过｜控件当前不可用')
                return False
            if 'unchecked' not in classes:
                return True
            if not self.safe_scroll_and_click(switch, label='原创声明开关', click_delay=.3):
                raise RuntimeError('原创声明开关点击失败')
            try:
                modal = self._find_visible_from_selectors([
                    'xpath://div[contains(concat(" ", normalize-space(@class), " "), " d-modal-mask ") and .//button[contains(normalize-space(.), "声明原创")]]',
                    LITERALS['XhsRpa.enable_original_declaration'][24],
                ], timeout=5, label='原创声明弹窗')
            except RpaError:
                raise
            except Exception:
                current = self._debug_find_child_element(wrapper, switch_selector, timeout=1, label='原创声明当前状态')
                if 'unchecked' not in set(str(current.attr('class') or '').split()):
                    return True
                raise RuntimeError('原创声明弹窗未出现')
            protocol_input = self._debug_find_child_element(modal, 'xpath:.//input[@type="checkbox"]', timeout=3, label='原创声明协议复选框')
            if not protocol_input.states.is_checked:
                clickable = self._debug_find_child_element(modal, LITERALS['XhsRpa.enable_original_declaration'][32], timeout=3, label='原创声明协议可点击区域')
                try:
                    label = self._debug_find_child_element(clickable, 'xpath:.//*[contains(concat(" ", normalize-space(@class), " "), " d-checkbox-label ")]', timeout=1, label='原创声明协议普通文字区域')
                except RpaError:
                    raise
                except Exception:
                    label = None
                target = label or clickable
                if not self.safe_scroll_and_click(target,
                        label='原创声明协议复选框' if target is clickable else '原创声明协议普通文字区域',
                        click_delay=.2, interaction_mode=InteractionMode.MODAL,
                        avoid_hit_selector='.custom-link, a', hit_target=clickable,
                        postcondition=lambda: bool(protocol_input.states.is_checked)):
                    raise RuntimeError('原创声明协议勾选失败')
            button = self._debug_find_child_element(modal, 'xpath:.//button[contains(normalize-space(.), "声明原创")]', timeout=3, label='声明原创按钮')
            for _ in range(20):
                self._check_stop()
                if button.states.is_enabled:
                    break
                self._sleep_with_stop(.2)
            else:
                raise RuntimeError('声明原创按钮未启用')
            if not self.safe_scroll_and_click(button, label='声明原创按钮', click_delay=.5, interaction_mode=InteractionMode.MODAL):
                raise RuntimeError('声明原创按钮点击失败')
            if not self._wait_element_hidden_or_deleted(modal, timeout=8, label='原创声明弹窗'):
                raise RuntimeError('原创声明弹窗关闭超时')
            self._log_info('原创声明：开启完成')
            return True
        except RpaError:
            raise
        except Exception as exc:
            self.sys_logger.debug(f'原创声明操作失败: {exc}')
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='原创声明操作失败')
            raise RuntimeError(f'窗口序号={self.seq} 原创声明操作失败')

    def _enable_original_declaration(self):
        if str(self.original_declaration or '').strip().lower() in {'开启', '启用', '1', 'true', '是'}:
            return self.enable_original_declaration()
        return False

    def set_scheduled_publish_time(self):
        t = self.scheduled_time
        if not t:
            raise RuntimeError(f'窗口序号={self.seq} 定时发布时间未配置')
        self._log_info(f'定时发布时间：开始设置｜{t}')
        try:
            self._reset_interaction_context('定时发布')
            switch_simulator = None
            for selector in [LITERALS['XhsRpa.set_scheduled_publish_time'][7]]:
                try:
                    switch_simulator = self._debug_find_element(selector, timeout=2, label='定时发布开关')
                except Exception:
                    switch_simulator = None
                if switch_simulator:
                    break
            if switch_simulator:
                if not self.safe_scroll_and_click(switch_simulator, label='定时发布开关', click_delay=.2):
                    raise RuntimeError('定时发布开关点击失败')
                self._sleep_with_stop(.5)
            picker = self._debug_find_element('xpath://div[contains(@class, "date-picker-container") and .//input[contains(@class, "d-text")]]', timeout=8, label='定时发布日期控件')
            if not self.safe_scroll_and_click(picker, label='定时发布日期控件', click=False):
                self.screenshot_mgr.capture(self.page, seq=self.seq, action='时间输入框定位失败')
                raise RuntimeError('时间输入框定位失败')
            time_input = self._find_visible_from_selectors([
                'xpath://div[contains(@class, "date-picker-container")]//div[contains(@class, "d-datepicker-input-filter") and contains(@class, "show")]//input[contains(@class, "d-text")]',
                'xpath://div[contains(@class, "date-picker-container")]//input[contains(@class, "d-text") and @value]',
                'xpath://div[contains(@class, "date-picker-container")]//input[contains(@class, "d-text")]',
            ], timeout=5, label='时间输入框')
            time_input.wait.displayed(timeout=8)
            current_value = time_input.property('value') or ''
            target_time = str(t).strip()
            if len(target_time) >= 19 and target_time[4] == '-' and target_time[7] == '-' and target_time[13] == ':':
                target_time = target_time[:16]
            self.sys_logger.debug(f'当前时间: {current_value} → 目标时间: {target_time}')
            self.safe_scroll_and_click(time_input, label='时间输入框', click_delay=.2)
            time_input.focus()
            self.page.actions.key_down('CTRL')
            self.page.actions.type('a')
            self.page.actions.key_up('CTRL')
            self.page.actions.type(f'{target_time}')
            self._log_info(f'定时发布时间：设置完成｜{target_time}')
        except RpaError:
            raise
        except Exception as exc:
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='定时发布时间设置异常')
            raise RuntimeError(f'窗口序号={self.seq} ' + format_playwright_error(exc, '定时发布时间设置'))

    def click_publish_button(self, button_name):
        self._log_info(f'提交{button_name}：开始')
        try:
            self._reset_interaction_context(f'点击{button_name}按钮')
            host = self._debug_find_element(f'xpath://xhs-publish-btn[@submit-text={self._xpath_literal(button_name)}]', timeout=8, label=f'{button_name}发布组件')
            if str(host.attr('submit-disabled') or '').lower() == 'true':
                raise RuntimeError(f'{button_name}按钮不可用')
            if str(host.attr('submit-loading') or '').lower() == 'true':
                raise RuntimeError(f'{button_name}按钮正在提交')
            # Host persistence must succeed before the original click path starts.
            self.host_notify('submit_intent')
            self._click_publish_button_in_shadow(host, button_name)
        except RpaError:
            raise
        except Exception as exc:
            self.screenshot_mgr.capture(self.page, seq=self.seq, action=f'{button_name}按钮点击异常')
            raise RuntimeError(f'窗口序号={self.seq} ' + format_playwright_error(exc, button_name + '按钮'))

    def _publish(self):
        try:
            if self.exec_type == '定时执行' and self.scheduled_time:
                self.set_scheduled_publish_time()
                self.click_publish_button('定时发布')
            else:
                self.click_publish_button('发布')
        except RpaError:
            raise
        except Exception:
            self.screenshot_mgr.capture(self.page, seq=self.seq, action='发布异常')
            raise RuntimeError(f'窗口序号={self.seq} 发布失败')
        try:
            if not self._wait_publish_result(timeout=15):
                raise RpaError('未检测到发布成功页', error_type=RPA_ERROR_PUBLISH_FAILED)
            self.host_notify('success_page')
            detail = f'定时发布 {str(self.scheduled_time)[:16]}' if self.exec_type == '定时执行' and self.scheduled_time else '立即发布'
            self._log_info(f'平台提交成功｜{detail}')
            return True
        except RpaError:
            raise
        except RuntimeError as exc:
            self.sys_logger.debug(f'发布结果检测原始异常: {exc}')
            self.sys_logger.warning('发布结果检测未完成，请检查页面结果')
            raise

    def _inject_trackers(self):
        hide_xiaohongshu_mask(self.page, sys_logger=self.sys_logger)
        inject_persistent_cursor_dot(self.page)

    def _post_publish_behavior(self):
        categories = ['美食', '美妆', '时尚', '出行', '知识', '兴趣爱好']

        def normal_sleep(mean, sigma=.3, min_val=None, max_val=None):
            seconds = random.gauss(mean, sigma)
            if min_val is not None:
                seconds = max(min_val, seconds)
            if max_val is not None:
                seconds = min(max_val, seconds)
            seconds = max(0, seconds)
            self._sleep_with_stop(seconds)
            return seconds

        def category_selectors(category):
            text = self._xpath_literal(category)
            return [f'xpath://div[contains(@class, "d-tabs-header")]//*[contains(@class, "d-tab") and normalize-space(.)={text}]']

        normal_sleep(3.5, sigma=.5, min_val=2.5, max_val=4.5)
        try:
            menu = self._find_visible_from_selectors([LITERALS['XhsRpa._post_publish_behavior'][12]], timeout=4, label='灵感导航')
            if not self.safe_scroll_and_click(menu, label='灵感导航', click_delay=.4):
                raise RuntimeError('灵感导航点击失败')
            normal_sleep(1.4, sigma=.3, min_val=.8, max_val=2)
            self._find_visible_from_selectors([selector for category in categories for selector in category_selectors(category)], timeout=8, label='灵感分类标签区域')
            available = [category for category in categories if self._find_first_visible_from_selectors(category_selectors(category))]
            if not available:
                return
            selected = random.sample(available, random.randint(1, min(2, len(available))))
            for category in selected:
                self._check_stop()
                try:
                    tab = self._find_visible_from_selectors(category_selectors(category), timeout=3, label=f'分类标签【{category}】')
                    if not self.safe_scroll_and_click(tab, label=f'分类标签【{category}】', click_delay=.3):
                        raise RuntimeError('分类标签点击失败')
                    self._sleep_with_stop(random.uniform(2, 3))
                    if random.random() < .4:
                        remaining = random.randint(200, 500)
                        while remaining > 0:
                            step = min(remaining, random.randint(60, 130))
                            self.page.actions.scroll(delta_y=step)
                            remaining -= step
                            normal_sleep(.1, sigma=.03, min_val=.05, max_val=.2)
                        normal_sleep(.5, sigma=.1, min_val=.25, max_val=.8)
                except RpaError:
                    raise
                except Exception as exc:
                    self.host_notify('post_publish_warning')
                    self.sys_logger.debug(f'浏览分类【{category}】失败，继续后续分类: {exc}')
        except RpaError:
            raise
        except Exception as exc:
            self.host_notify('post_publish_warning')
            self.sys_logger.debug(f'发布后浏览行为执行失败，忽略该步骤: {exc}')

    def prepare_note(self):
        """Shared original pre-submit steps; extracted for the test UI."""
        exec_display = self.exec_type or '未配置执行类型'
        if self.exec_type == '定时执行' and self.scheduled_time:
            exec_display = f'定时发布 {str(self.scheduled_time)[:16]}'
        elif self.exec_type == '立即执行':
            exec_display = '立即发布'
        self._log_info(f'任务信息｜小红书｜{self.note_type}｜{exec_display}')
        self._log_info(f'标题｜{self.note_title}')
        self._log_info(f'素材｜{self._material_summary()}')
        self._check_stop()
        self._url_check_login_status(check_login_url='account.xiaohongshu.com')
        self._check_stop()
        self._wait_for_page_load_push()
        self._check_stop()
        self._inject_trackers()
        self._check_stop()
        self._click_publish_and_upload(btn_text='上传图文' if self.note_type == '图文' else '上传视频')
        self._check_stop()
        self._retract_sidebar()
        self._check_stop()
        self._upload_images_video(btn_text='上传图片' if self.note_type == '图文' else '上传视频')
        hide_xiaohongshu_mask(self.page, sys_logger=self.sys_logger)
        if self.note_type == '视频':
            self._check_stop()
            self._upload_cover_video()
        self._check_stop()
        self._fill_title()
        self._check_stop()
        self._fill_content_and_topics()
        self._check_stop()
        self._enable_original_declaration()
        self._check_stop()
        self._select_content_declaration()
        self._check_stop()
        self._select_location()
        self._check_stop()
        self._select_group_chat()
        self._check_stop()
        self._handle_product()

    def exec_fill_only(self):
        """Recovery test mode: retain the filled page, never submit or mark published."""
        self.prepare_note()
        self._check_stop()
        if self.exec_type == '定时执行' and self.scheduled_time:
            self.set_scheduled_publish_time()
        self._log_info('填写测试完成｜未点击发布，请在浏览器中核对')
        return True

    def exec_push(self):
        self.prepare_note()
        self._check_stop()
        if not self._publish():
            raise RuntimeError(f'窗口序号={self.seq} 未检测到发布成功页')
        self._check_stop()
        self._post_publish_behavior()
        self._check_stop()
        self._click_publish_and_upload(btn_text='上传图文')
        return True
