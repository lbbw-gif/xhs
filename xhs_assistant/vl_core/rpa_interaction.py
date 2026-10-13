"""Interaction engine reconstructed from the archived 20260830-click-area-v7 code.

JavaScript is verbatim evidence; Python control flow is reconstructed source.
Diagnostic wording is shortened without changing the interaction decisions.
"""
from __future__ import annotations
from dataclasses import dataclass
import random
import time
from .rpa_mouse_scroll import SafeHumanMouse
from .rpa_interaction_literals import LITERALS

INTERACTION_ENGINE_REVISION = '20260830-click-area-v7'


class InteractionMode:
    NORMAL = 'normal'
    LARGE_EDITOR = 'large_editor'
    MODAL = 'modal'
    TRANSIENT = 'transient'
    HOVER_TARGET = 'hover_target'


class MotionMode:
    HUMANIZED = 'humanized'
    DIRECT = 'direct'


class PointPolicy:
    RANDOM_SAFE = 'random_safe'
    ELEMENT_CENTER = 'element_center'
    TOP_CENTER = 'top_center'
    EDITOR_START = 'editor_start'


@dataclass(frozen=True)
class _Profile:
    point_policy: str
    motion_mode: str
    placement: str
    scan_hittable_area: bool
    attempts: int
    hit_test_first: bool


_PROFILES = {
    InteractionMode.NORMAL: _Profile(PointPolicy.RANDOM_SAFE, MotionMode.HUMANIZED, 'safe_center', True, 3, False),
    InteractionMode.LARGE_EDITOR: _Profile(PointPolicy.EDITOR_START, MotionMode.HUMANIZED, 'safe_anchor', True, 3, False),
    InteractionMode.MODAL: _Profile(PointPolicy.RANDOM_SAFE, MotionMode.HUMANIZED, 'visible', True, 6, True),
    InteractionMode.TRANSIENT: _Profile(PointPolicy.RANDOM_SAFE, MotionMode.HUMANIZED, 'no_scroll', True, 3, True),
    InteractionMode.HOVER_TARGET: _Profile(PointPolicy.RANDOM_SAFE, MotionMode.DIRECT, 'no_scroll', True, 2, True),
}


class RpaInteractionEngine:
    def __init__(self, page, *, logger=None, stop_check=None, sleep_callback=None,
                 fixed_blocker_selectors=(), modal_scope_selector='',
                 propagate_exceptions=(), sequence=None):
        self.page = page
        self.logger = logger
        self.stop_check = stop_check
        self.sleep_callback = sleep_callback
        self.fixed_blocker_selectors = tuple(fixed_blocker_selectors or ())
        self.modal_scope_selector = modal_scope_selector or '[role="dialog"], dialog, [aria-modal="true"]'
        self.propagate_exceptions = tuple(propagate_exceptions or ())
        self.sequence = sequence
        self._debug(f'交互引擎版本={INTERACTION_ENGINE_REVISION}')

    def _check_stop(self):
        if self.stop_check and self.stop_check():
            raise RuntimeError('RPA 交互已取消')

    def _sleep(self, seconds):
        if self.sleep_callback:
            self.sleep_callback(seconds)
        else:
            time.sleep(max(0., seconds))

    def _debug(self, message):
        if self.logger:
            prefix = f'窗口序号={self.sequence} ' if self.sequence is not None else ''
            self.logger.debug(prefix + message)

    @staticmethod
    def _resolve_profile(mode):
        try:
            return _PROFILES[mode]
        except KeyError as exc:
            raise ValueError(f'不支持的交互模式: {mode}') from exc

    @staticmethod
    def _resolve_target(element):
        target = element
        for _ in range(6):
            try:
                if target and target.states.is_displayed:
                    width, height = target.rect.size
                    if float(width) > 2 and float(height) > 2:
                        return target
            except Exception:
                pass
            try:
                parent = target.parent(timeout=0)
            except Exception:
                break
            if not parent or parent == target:
                break
            target = parent
        return element

    def _viewport_size(self):
        width, height = self.page.rect.viewport_size_with_scrollbar
        return float(width), float(height)

    def _element_metrics(self, element):
        try:
            result = element.run_js(LITERALS['RpaInteractionEngine._element_metrics'][1])
            if isinstance(result, dict) and result.get('width') is not None:
                return {key: float(value or 0) for key, value in result.items()}
        except Exception:
            pass
        left, top = element.rect.viewport_location
        width, height = element.rect.size
        return dict(left=float(left), top=float(top), width=float(width), height=float(height),
                    paddingLeft=0., paddingTop=0., lineHeight=20.)

    def _preferred_point(self, element, point_policy):
        m = self._element_metrics(element)
        left, top, width, height = (m[k] for k in ('left', 'top', 'width', 'height'))
        if point_policy == PointPolicy.EDITOR_START:
            dx = max(10., m['paddingLeft'] + 10.)
            dy = max(8., m['paddingTop'] + min(m['lineHeight'] * .55, 18.))
            return left + min(dx, max(3., width - 3.)), top + min(dy, max(3., height - 3.))
        if point_policy == PointPolicy.TOP_CENTER:
            return left + width / 2, top + min(max(6., height * .12), height / 2)
        return left + width / 2, top + height / 2

    def _safe_bounds(self, element):
        width, height = self._viewport_size()
        selectors = ','.join(self.fixed_blocker_selectors)
        try:
            result = element.run_js(LITERALS['RpaInteractionEngine._safe_bounds'][2],
                                    width, height, selectors, self.modal_scope_selector)
            if isinstance(result, dict):
                try:
                    collapsed = (float(result['right']) <= float(result['left']) + 8 or
                                 float(result['bottom']) <= float(result['top']) + 8)
                except (KeyError, TypeError, ValueError):
                    collapsed = True
                base = result.get('baseBounds')
                if collapsed and isinstance(base, dict):
                    self._debug(f'候选遮挡导致安全区域无效，恢复原作用域: {result}')
                    return {**base, 'baseBounds': base, 'blockers': result.get('blockers', []),
                            'scoped': bool(result.get('scoped')), 'boundsRecovered': True}
                return result
        except Exception as exc:
            self._debug(f'安全视口计算失败，使用浏览器视口: {exc}')
        return dict(left=8., top=8., right=width - 8., bottom=height - 8., blockers=[], scoped=False)

    @staticmethod
    def _target_band(bounds, point_policy, placement):
        left, top, right, bottom = (float(bounds[k]) for k in ('left', 'top', 'right', 'bottom'))
        width, height = max(0., right - left), max(0., bottom - top)
        if placement == 'visible':
            return left, top, right, bottom
        if point_policy == PointPolicy.EDITOR_START:
            return left + width * .1, top + height * .22, left + width * .55, top + height * .48
        return left + width * .27, top + height * .27, left + width * .73, top + height * .68

    @staticmethod
    def _point_in_bounds(point, bounds, padding=0.):
        x, y = point
        left, top, right, bottom = bounds
        return x >= left + padding and x <= right - padding and y >= top + padding and y <= bottom - padding

    @staticmethod
    def _clickable_area_requirements(element_metrics, bounds):
        ew, eh = max(0., float(element_metrics['width'])), max(0., float(element_metrics['height']))
        bw, bh = max(0., float(bounds[2]) - float(bounds[0])), max(0., float(bounds[3]) - float(bounds[1]))
        base_width, base_height = min(ew, min(32., max(16., ew * .35))), min(eh, min(24., max(14., eh * .45)))
        sx, sy = min(10., max(2., bw * .04)), min(10., max(2., bh * .04))
        ex, ey = min(8., max(2., ew * .12)), min(8., max(2., eh * .12))
        return dict(requiredWidth=min(ew, max(base_width, sx + ex + 6.)),
                    requiredHeight=min(eh, max(base_height, sy + ey + 6.)),
                    safeInsetX=sx, safeInsetY=sy, elementInsetX=ex, elementInsetY=ey, minimumCandidateSpan=6.)

    @classmethod
    def _visible_intersection(cls, element_metrics, bounds):
        m = element_metrics
        left, top = max(float(m['left']), float(bounds[0])), max(float(m['top']), float(bounds[1]))
        right = min(float(m['left']) + float(m['width']), float(bounds[2]))
        bottom = min(float(m['top']) + float(m['height']), float(bounds[3]))
        width, height = max(0., right - left), max(0., bottom - top)
        ew, eh = max(0., float(m['width'])), max(0., float(m['height']))
        requirements = cls._clickable_area_requirements(m, bounds)
        rw, rh = float(requirements['requiredWidth']), float(requirements['requiredHeight'])
        return dict(left=left, top=top, right=right, bottom=bottom, width=width, height=height,
                    requiredWidth=rw, requiredHeight=rh, sufficient=ew > 2. and eh > 2. and width >= rw and height >= rh)

    @staticmethod
    def _visible_scroll_adjustment(element_metrics, visible, bounds, margin=4.):
        left, top = float(element_metrics['left']), float(element_metrics['top'])
        right, bottom = left + float(element_metrics['width']), top + float(element_metrics['height'])
        sl, st, sr, sb = map(float, bounds)
        margin = max(0., float(margin))
        if float(visible['height']) < float(visible['requiredHeight']):
            required = float(visible['requiredHeight'])
            if top < st:
                return 'vertical', False, max(1., st + required + margin - bottom)
            return 'vertical', True, max(1., top - (sb - required - margin))
        if float(visible['width']) < float(visible['requiredWidth']):
            required = float(visible['requiredWidth'])
            if left < sl:
                return 'horizontal', False, max(1., sl + required + margin - right)
            return 'horizontal', True, max(1., left - (sr - required - margin))
        return None

    def _scroll_host_for_direction(self, element, axis, positive):
        current = element
        for _ in range(32):
            try:
                current = current.parent(timeout=0)
            except Exception:
                break
            if not current:
                break
            try:
                metrics = current.run_js(LITERALS['RpaInteractionEngine._scroll_host_for_direction'][4])
                key = 'Width' if axis == 'horizontal' else 'Height'
                size = float(metrics.get('scroll' + key) or 0)
                client = float(metrics.get('client' + key) or 0)
                position = float(metrics.get('scrollLeft' if axis == 'horizontal' else 'scrollTop') or 0)
                overflow = str(metrics.get('overflowX' if axis == 'horizontal' else 'overflowY') or '')
                tag = str(metrics.get('tag') or '').upper()
                can_scroll = size - client - position > 1 if positive else position > 1
                if size > client + 2 and can_scroll and (overflow in {'auto', 'scroll', 'overlay'} or tag in {'BODY', 'HTML'}):
                    return current, metrics
            except Exception:
                continue
        return None, None

    def _find_scroll_activation_point(self, host, *, axis, bounds):
        try:
            result = host.run_js(LITERALS['RpaInteractionEngine._find_scroll_activation_point'][1], axis, bounds)
            return result if isinstance(result, dict) else None
        except Exception as exc:
            self._debug(f'滚轮落点归属验算不可用，使用容器矩形降级: {exc}')
            return dict(x=(float(bounds['left']) + float(bounds['right'])) / 2.,
                        y=(float(bounds['top']) + float(bounds['bottom'])) / 2., hit='unverified-fallback', fallback=True)

    def _move_to_scroll_activation_point(self, host, *, axis, bounds, label):
        for attempt in range(1, 3):
            point = self._find_scroll_activation_point(host, axis=axis, bounds=bounds)
            if not point:
                return None
            SafeHumanMouse.move_to_point(self.page, point['x'], point['y'])
            self._sleep(random.uniform(.06, .12))
            if point.get('fallback'):
                return point
            current = self._find_scroll_activation_point(host, axis=axis, bounds=dict(
                left=float(point['x']) - .5, top=float(point['y']) - .5,
                right=float(point['x']) + .5, bottom=float(point['y']) + .5, exact=True))
            if current:
                return point
            self._debug(f'{label} 鼠标移动后滚轮落点被浮层占用，重新选择: 尝试={attempt}/2')
        return None

    def _click_horizontal_scrollbar_arrow(self, host, metrics, *, positive, safe, label):
        try:
            left, top = host.rect.viewport_location
            width, height = host.rect.size
            ow, oh = float(metrics.get('offsetWidth') or width), float(metrics.get('offsetHeight') or height)
            cw, ch = float(metrics.get('clientWidth') or 0), float(metrics.get('clientHeight') or 0)
            bl, bt, br, bb = (float(metrics.get(k) or 0) for k in ('borderLeft', 'borderTop', 'borderRight', 'borderBottom'))
            hbar, vbar = oh - ch - bt - bb, ow - cw - bl - br
            if hbar < 6:
                return False
            track_left, track_right = float(left) + bl, float(left) + ow - br - max(0., vbar)
            arrow = min(hbar, max(6., track_right - track_left))
            x = track_right - arrow / 2 if positive else track_left + arrow / 2
            y = float(top) + oh - bb - hbar / 2
            x = min(float(safe['right']) - 3., max(float(safe['left']) + 3., x))
            y = min(float(safe['bottom']) - 3., max(float(safe['top']) + 3., y))
            SafeHumanMouse.move_to_point(self.page, x, y)
            self._sleep(random.uniform(.08, .14))
            self.page.actions.click()
            self._sleep(random.uniform(.22, .36))
            return True
        except Exception as exc:
            self._debug(f'{label} 真实点击横向滚动条箭头失败: {exc}')
            return False

    def _scroll_point_into_safe_area(self, element, *, point_policy, placement, label):
        active_scroll_area = None
        active_scroll_point = None
        for step_index in range(20):
            self._check_stop()
            point = self._preferred_point(element, point_policy)
            safe = self._safe_bounds(element)
            broad = tuple(float(safe[k]) for k in ('left', 'top', 'right', 'bottom'))
            adjustment = None
            if placement == 'visible':
                metrics = self._element_metrics(element)
                visible = self._visible_intersection(metrics, broad)
                if visible['sufficient']:
                    return True
                if float(metrics['width']) <= 32. and float(metrics['height']) <= 32. and self._point_in_bounds(point, broad):
                    hit = self.point_hits_element(element, point[0], point[1])
                    if isinstance(hit, dict) and hit.get('ok'):
                        return True
                adjustment = self._visible_scroll_adjustment(metrics, visible, broad)
            if placement == 'no_scroll':
                return bool(self._visible_intersection(self._element_metrics(element), broad)['sufficient'])
            x, y = point
            if placement == 'visible':
                if not adjustment:
                    return False
                axis, positive, distance = adjustment
                before = y if axis == 'vertical' else x
            else:
                target = self._target_band(safe, point_policy, placement)
                if self._point_in_bounds(point, target):
                    return True
                if (placement == 'safe_center' and self._point_in_bounds(point, broad, padding=2.) and
                        self._point_in_bounds(point, (target[0] - 8., target[1] - 8., target[2] + 8., target[3] + 8.))):
                    return True
                left, top, right, bottom = target
                if y < top or y > bottom:
                    axis, positive = 'vertical', y > bottom
                    distance, before = (y - bottom if positive else top - y), y
                else:
                    axis, positive = 'horizontal', x > right
                    distance, before = (x - right if positive else left - x), x
            host, metrics = self._scroll_host_for_direction(element, axis, positive)
            if not host:
                return placement != 'visible' and self._point_in_bounds(point, broad, padding=2.)
            if distance <= 32:
                pixels = max(2, int(distance + .999))
            elif distance <= 120:
                pixels = int(max(24, distance * random.uniform(.88, .98)))
            else:
                pixels = int(min(320, max(60, distance * random.uniform(.78, .9))))
            signed = pixels if positive else -pixels
            hl, ht = host.rect.viewport_location
            hw, hh = host.rect.size
            vw, vh = self._viewport_size()
            vl, vt = max(18., float(hl), float(safe['left'])), max(18., float(ht), float(safe['top']))
            vr = min(vw - 18., float(hl) + float(hw), float(safe['right']))
            vb = min(vh - 18., float(ht) + float(hh), float(safe['bottom']))
            area = (id(host), axis, str(metrics.get('tag') or ''), str(metrics.get('className') or ''),
                    round(float(metrics.get('clientWidth') or 0)), round(float(metrics.get('clientHeight') or 0)))
            can_use_wheel = vr - vl > 12 and vb - vt > 12
            bounds = dict(left=vl, top=vt, right=vr, bottom=vb)
            if can_use_wheel and area != active_scroll_area:
                active_scroll_point = self._move_to_scroll_activation_point(host, axis=axis, bounds=bounds, label=label)
                can_use_wheel = bool(active_scroll_point)
                active_scroll_area = area if can_use_wheel else None
            wheel_error = None
            if can_use_wheel:
                try:
                    self.page.actions.scroll(delta_y=signed if axis == 'vertical' else 0,
                                             delta_x=signed if axis == 'horizontal' else 0)
                    self._sleep(random.uniform(.09, .18))
                except Exception as exc:
                    wheel_error = exc
            after_point = self._preferred_point(element, point_policy)
            after = after_point[1] if axis == 'vertical' else after_point[0]
            if abs(after - before) >= 1:
                continue
            retry_error = None
            if can_use_wheel:
                try:
                    active_scroll_point = self._move_to_scroll_activation_point(host, axis=axis, bounds=bounds, label=label)
                    if not active_scroll_point:
                        raise RuntimeError('未找到可用的滚轮重试落点')
                    if axis == 'horizontal':
                        self.page.actions.key_down('SHIFT')
                        try:
                            self.page.actions.scroll(delta_y=signed, delta_x=0)
                        finally:
                            self.page.actions.key_up('SHIFT')
                    else:
                        self.page.actions.scroll(delta_y=signed, delta_x=0)
                    self._sleep(random.uniform(.09, .18))
                    after_point = self._preferred_point(element, point_policy)
                    after = after_point[1] if axis == 'vertical' else after_point[0]
                except Exception as exc:
                    retry_error = exc
            if abs(after - before) < 1:
                if axis == 'horizontal' and can_use_wheel:
                    if self._click_horizontal_scrollbar_arrow(host, metrics, positive=positive, safe=safe, label=label):
                        after = self._preferred_point(element, point_policy)[0]
                        if abs(after - before) >= 1:
                            continue
                self._debug(f'{label} {axis}真实滚轮未产生位移: {retry_error or wheel_error}')
                return False
        self._debug(f'{label} 分段滚动超过最大步数')
        return False

    def prepare(self, element, *, label='元素', point_policy=PointPolicy.ELEMENT_CENTER, placement='safe_center'):
        self._check_stop()
        if not element:
            return False
        return self._scroll_point_into_safe_area(self._resolve_target(element), point_policy=point_policy,
                                                placement=placement, label=label)

    def point_hits_element(self, element, x, y, avoid_hit_selector=''):
        try:
            return element.run_js(LITERALS['RpaInteractionEngine.point_hits_element'][1],
                                  float(x), float(y), str(avoid_hit_selector or ''))
        except Exception as exc:
            return dict(ok=False, reason=str(exc))

    def _find_hittable_point(self, element, *, point_policy, avoid_hit_selector, allow_narrow=False):
        if point_policy in {PointPolicy.EDITOR_START, PointPolicy.TOP_CENTER}:
            base_x, base_y = self._preferred_point(element, point_policy)
            for dx, dy in ((0, 0), (8, 0), (-8, 0), (0, 6), (12, 6), (-12, 6)):
                x, y = base_x + dx, base_y + dy
                hit = self.point_hits_element(element, x, y, avoid_hit_selector)
                if isinstance(hit, dict) and hit.get('ok'):
                    return dict(x=x, y=y, hit=hit.get('hit'))
            if point_policy == PointPolicy.TOP_CENTER:
                return None
        metrics = self._element_metrics(element)
        if float(metrics['width']) <= 32. and float(metrics['height']) <= 32.:
            x, y = self._preferred_point(element, point_policy)
            hit = self.point_hits_element(element, x, y, avoid_hit_selector)
            if isinstance(hit, dict) and hit.get('ok'):
                return dict(x=x, y=y, hit=hit.get('hit'))
        try:
            safe = self._safe_bounds(element)
            bounds = tuple(float(safe[k]) for k in ('left', 'top', 'right', 'bottom'))
            requirements = self._clickable_area_requirements(metrics, bounds)
            result = element.run_js(LITERALS['RpaInteractionEngine._find_hittable_point'][13], safe,
                                    str(avoid_hit_selector or ''), bool(allow_narrow), requirements)
            if isinstance(result, dict) and result.get('x') is not None:
                return result
            if isinstance(result, dict) and result.get('scanFailed'):
                self._debug(f'目标可见区域扫描无真实命中点: {result}')
            return None
        except Exception as exc:
            self._debug(f'扫描真实可点击区域失败: {exc}')
            return None

    def interact(self, element, *, label='元素', click_delay=.2, click=True,
                 interaction_mode=InteractionMode.NORMAL, motion_mode=None, point_policy=None,
                 avoid_hit_selector='', scan_hittable_area=None, hit_test_first=None,
                 hit_target=None, element_getter=None, postcondition=None):
        profile = self._resolve_profile(interaction_mode)
        motion, policy = motion_mode or profile.motion_mode, point_policy or profile.point_policy
        scan = profile.scan_hittable_area if scan_hittable_area is None else scan_hittable_area
        first = profile.hit_test_first if hit_test_first is None else bool(hit_test_first)
        attempts = 8 if avoid_hit_selector else profile.attempts
        current, last_reason = element, None
        for attempt in range(1, attempts + 1):
            self._check_stop()
            try:
                if attempt > 1 and element_getter:
                    current = element_getter()
                if not current:
                    last_reason = '元素不存在'
                    continue
                target = self._resolve_target(current)
                validation_target = hit_target or target
                if callable(hit_target):
                    validation_target = hit_target(current)
                candidate = None
                if scan and first:
                    candidate = self._find_hittable_point(target, point_policy=policy, avoid_hit_selector=avoid_hit_selector)
                if not isinstance(candidate, dict):
                    if not self._scroll_point_into_safe_area(target, point_policy=policy, placement=profile.placement, label=label):
                        if profile.placement == 'visible' and scan:
                            candidate = self._find_hittable_point(target, point_policy=policy,
                                                                  avoid_hit_selector=avoid_hit_selector, allow_narrow=True)
                        if not isinstance(candidate, dict):
                            last_reason = '交互点无法滚入安全区域'
                            continue
                try:
                    if attempt > 1:
                        target.wait.stop_moving(timeout=2)
                    if not target.wait.clickable(timeout=5):
                        last_reason = '元素未进入可点击状态'
                        continue
                except Exception:
                    pass
                if not isinstance(candidate, dict):
                    candidate = self._find_hittable_point(target, point_policy=policy, avoid_hit_selector=avoid_hit_selector) if scan else None
                if not isinstance(candidate, dict):
                    if scan:
                        last_reason = '未找到真实命中目标的点击点'
                        continue
                    x, y = self._preferred_point(target, policy)
                    candidate = dict(x=x, y=y)
                x, y = float(candidate['x']), float(candidate['y'])
                SafeHumanMouse.move_to_point(self.page, x, y, motion_mode=motion)
                self._sleep(.12)
                hit = self.point_hits_element(validation_target, x, y, avoid_hit_selector)
                if not isinstance(hit, dict) or not hit.get('ok'):
                    last_reason = f'最终坐标未命中目标: {hit}'
                    continue
                if not click:
                    return True
                self.page.actions.click()
                self._sleep(click_delay)
                if postcondition and not postcondition():
                    last_reason = '点击后业务状态未满足'
                    continue
                return True
            except Exception as exc:
                if self.propagate_exceptions and isinstance(exc, self.propagate_exceptions):
                    raise
                last_reason = str(exc)
                self._debug(f'{label} 交互异常: 尝试={attempt}/{attempts}, {exc}')
        self._debug(f'{label} 交互闭环失败: {last_reason}')
        return False
