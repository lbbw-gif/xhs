"""Reconstructed mouse geometry/movement; long JS literals extracted verbatim."""
import math
import random
import time
from .tools import human_sleep, format_playwright_error
from .rpa_mouse_scroll_literals import LITERALS


def get_window_size_and_viewport_center(page):
    return page.run_js(LITERALS['get_window_size_and_viewport_center'][1])


def is_in_viewport(page, locator, sys_logger=None):
    viewport_width = page.run_js('return window.innerWidth')
    viewport_height = page.run_js('return window.innerHeight')
    if viewport_width is None or viewport_height is None:
        return False
    try:
        left, top = locator.rect.viewport_location
        width, height = locator.rect.size
        if None in (left, top, width, height):
            return False
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'获取元素位置失败: {e}')
        return False
    center_x, center_y = left + width / 2, top + height / 2
    return center_x > 0 and center_x < viewport_width and center_y > 0 and center_y < viewport_height


def hide_xiaohongshu_mask(page, sys_logger=None):
    time.sleep(random.uniform(1, 2))
    js_script = LITERALS['hide_xiaohongshu_mask'][3]
    try:
        page.run_js(js_script)
        time.sleep(random.uniform(1, 2))
        if sys_logger:
            sys_logger.debug('已隐藏小红书反馈和客服浮层，保留发布组件原始交互')
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'JS执行容错: {e}')
    human_sleep(0.5, 1)


def contain_enable_button_menu(page):
    time.sleep(random.uniform(1, 2))
    page.run_js(LITERALS['contain_enable_button_menu'][3])
    time.sleep(random.uniform(1, 2))


def contain_enable_button_push(page):
    time.sleep(random.uniform(1, 2))
    page.run_js("\n        let publishHost = document.querySelector('xhs-publish-btn');\n        if(publishHost) {\n            publishHost.style.pointerEvents = '';\n        }\n    ")
    time.sleep(random.uniform(1, 2))


def inject_persistent_cursor_dot(page):
    page.run_js(LITERALS['inject_persistent_cursor_dot'][1])


class SafeHumanMouse:
    @staticmethod
    def random_point_in_rect(left, top, width, height, padding_ratio=0.15):
        left, top = float(left), float(top)
        width, height = max(0.0, float(width)), max(0.0, float(height))
        pad_x = min(max(2.0, width * padding_ratio), max(0.0, width / 2 - 1))
        pad_y = min(max(2.0, height * padding_ratio), max(0.0, height / 2 - 1))
        min_x, max_x = left + pad_x, left + width - pad_x
        min_y, max_y = top + pad_y, top + height - pad_y
        center_x, center_y = (min_x + max_x) / 2, (min_y + max_y) / 2
        sigma_x, sigma_y = max(0.0, (max_x - min_x) / 6), max(0.0, (max_y - min_y) / 6)
        target_x = random.gauss(center_x, sigma_x) if sigma_x else center_x
        target_y = random.gauss(center_y, sigma_y) if sigma_y else center_y
        return max(min_x, min(max_x, target_x)), max(min_y, min(max_y, target_y))

    @staticmethod
    def move_to_point(page, target_x, target_y, steps=None, motion_mode='humanized', duration=None):
        target_x, target_y = float(target_x), float(target_y)
        if motion_mode not in {'humanized', 'direct'}:
            raise ValueError(f'不支持的鼠标移动模式: {motion_mode}')
        current_pos = page.run_js(LITERALS['SafeHumanMouse.move_to_point'][3])
        start_x, start_y = float(current_pos.get('x', 0)), float(current_pos.get('y', 0))
        delta_x, delta_y = target_x - start_x, target_y - start_y
        distance = (delta_x ** 2 + delta_y ** 2) ** 0.5
        if motion_mode == 'direct':
            move_duration = duration
            if move_duration is None:
                move_duration = max(0.08, min(0.32, 0.06 + distance / 1800))
            page.actions.move_to((target_x, target_y), duration=float(move_duration))
        elif distance <= 1:
            page.actions.move_to((target_x, target_y), duration=0.03)
        else:
            step_count = int(steps) if steps else int(distance / 26) + 6
            step_count = max(8, min(32, step_count))
            perpendicular_x, perpendicular_y = -delta_y / distance, delta_x / distance
            curve_side = random.choice((-1.0, 1.0))
            curve_size = min(115.0, distance * random.uniform(0.16, 0.28))
            if distance < 40:
                curve_size *= 0.55
            curve_size *= curve_side
            cp1_ratio, cp2_ratio = random.uniform(0.24, 0.34), random.uniform(0.66, 0.78)
            cp1_curve, cp2_curve = curve_size * random.uniform(0.85, 1.05), curve_size * random.uniform(0.65, 0.95)
            cp1_x, cp1_y = start_x + delta_x * cp1_ratio + perpendicular_x * cp1_curve, start_y + delta_y * cp1_ratio + perpendicular_y * cp1_curve
            cp2_x, cp2_y = start_x + delta_x * cp2_ratio + perpendicular_x * cp2_curve, start_y + delta_y * cp2_ratio + perpendicular_y * cp2_curve
            total_duration = max(0.16, min(0.52, 0.1 + distance / 1600)) * random.uniform(0.9, 1.12)
            point_duration = total_duration / step_count
            actions = page.actions
            for index in range(1, step_count + 1):
                raw_t = index / step_count
                t = raw_t * raw_t * (3 - 2 * raw_t)
                x = (1-t)**3 * start_x + 3*(1-t)**2*t*cp1_x + 3*(1-t)*t**2*cp2_x + t**3*target_x
                y = (1-t)**3 * start_y + 3*(1-t)**2*t*cp1_y + 3*(1-t)*t**2*cp2_y + t**3*target_y
                taper = max(0.0, math.sin(math.pi * raw_t))
                jitter = min(1.2, 0.35 + distance / 900) * taper
                x += random.gauss(0, jitter)
                y += random.gauss(0, jitter)
                actions.move_to((x, y), duration=point_duration * random.uniform(0.85, 1.15))
            actions.move_to((target_x, target_y), duration=random.uniform(0.025, 0.055))
        page.run_js('window.realMouseX = arguments[0]; window.realMouseY = arguments[1];', target_x, target_y)
        human_sleep(0.08, 0.18)

    @staticmethod
    def move_to_fixed_position(page, target_x, target_y, steps=None, motion_mode='humanized', duration=None):
        return SafeHumanMouse.move_to_point(page, target_x, target_y, steps=steps, motion_mode=motion_mode, duration=duration)

    @staticmethod
    def move_inside_element(page, element, motion_mode='humanized', duration=None):
        left, top = element.rect.viewport_location
        width, height = element.rect.size
        viewport_width, viewport_height = page.rect.viewport_size_with_scrollbar
        viewport_width, viewport_height = float(viewport_width), float(viewport_height)
        visible_left, visible_top = max(float(left), 0.0), max(float(top), 0.0)
        visible_right, visible_bottom = min(float(left + width), viewport_width), min(float(top + height), viewport_height)
        visible_width, visible_height = visible_right - visible_left, visible_bottom - visible_top
        if visible_width <= 2 or visible_height <= 2:
            raise ValueError(f'元素没有足够的可见区域用于鼠标移动: rect=({left}, {top}, {width}, {height}), viewport=({viewport_width}, {viewport_height})')
        target_x, target_y = SafeHumanMouse.random_point_in_rect(visible_left, visible_top, visible_width, visible_height)
        SafeHumanMouse.move_to_point(page, target_x, target_y, motion_mode=motion_mode, duration=duration)
        return target_x, target_y


def scroll_to_and_click(page, locator, click_delay=2, click=True, custom_xy=None):
    try:
        if custom_xy is not None:
            cx, cy = custom_xy
            left, top = locator.rect.viewport_location
            final_x, final_y = left + cx, top + cy
            SafeHumanMouse.move_to_fixed_position(page, final_x, final_y)
        else:
            SafeHumanMouse.move_inside_element(page, locator)
        if click:
            human_sleep(0.12, 0.3)
            page.actions.click()
        human_sleep(click_delay, click_delay + 0.5)
        return True
    except Exception:
        return False


def init():
    pass
