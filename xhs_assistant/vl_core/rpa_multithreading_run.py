"""Evidence-based reconstruction of browser lifecycle, slots and execution.

Source control flow follows original bytecode; diagnostic wording is simplified.
Real native state operations and full platform execution remain unverified.
"""
from queue import Empty, Queue
import ctypes
import logging
import sys
import traceback
from math import ceil
import threading
import time
from urllib.parse import urlparse
import psutil
# Keep API-only imports usable before native dependencies are installed.
# Native calls fail explicitly when pywin32 is absent; never fake success.
try:
    import win32gui
    import win32process
    import win32con
except ImportError:
    win32gui = win32process = win32con = None
from DrissionPage import Chromium
from .rpa_bitbrowser_api import (find_window_by_seq, launch_or_reuse_window,
    arrange_bitbrowser_windows, get_debug_ports, close_bitbrowser_window, check_bitbrowser_port)
from .rpa_primary_screen_info import get_primary_screen_info
from .rpa_error_types import RPA_ERROR_CANCELLED
from .rpa_error_utils import RpaError, classify_rpa_error

DEFAULT_BROWSER_ARGS = ['--force-device-scale-factor=0.75']
CHROMIUM_WINDOW_CLASS = 'Chrome_WidgetWin_1'
RESTORED_WINDOW_SETTLE_SECONDS = 1.2
ARRANGED_WINDOW_SETTLE_SECONDS = 0.8
RESTORED_WINDOW_INTERVAL_SECONDS = 0.8
BROWSER_SETUP_TIMEOUT_SECONDS = 30.0
BROWSER_SETUP_POLL_SECONDS = 0.2

SHADOW_DOM_OPEN_SCRIPT = """
(function() {
    'use strict';
    if (Element.prototype._attachShadow) {
        return;
    }
    Element.prototype._attachShadow = Element.prototype.attachShadow;
    Element.prototype.attachShadow = function(option) {
        return this._attachShadow({
            ...(option || {}),
            mode: 'open'
        });
    };
})();
"""


def get_running_browser_scale_factor(ws_url, fallback=1.0, sys_logger=None, seq=None):
    fallback = fallback if fallback and fallback > 0 else 1.0
    try:
        debug_port = urlparse(str(ws_url)).port
        if not debug_port:
            raise RuntimeError('WebSocket地址缺少调试端口')
        pid = get_pid_by_port(int(debug_port), sys_logger)
        if not pid:
            raise RuntimeError(f'未找到调试端口 {debug_port} 对应的浏览器进程')
        scale = get_browser_scale_factor(psutil.Process(pid).cmdline())
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 实际浏览器缩放比例: {scale:g} (PID={pid}, 调试端口={debug_port})')
        return scale
    except Exception as e:
        if sys_logger:
            sys_logger.warning(f'窗口序号={seq} 读取实际浏览器缩放失败，使用回退值{fallback:g}: {e}')
        return fallback


def _inject_shadow_dom_open_script(page, seq=None, sys_logger=None):
    try:
        page.run_cdp('Page.addScriptToEvaluateOnNewDocument', source=SHADOW_DOM_OPEN_SCRIPT)
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 已预注入 Shadow DOM open 脚本')
        return True
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 页面兼容脚本预注入原始异常: {e}')
            sys_logger.warning(f'窗口序号={seq} 页面兼容处理未完成，后续将使用坐标方式继续')
        return False


def _sleep_with_stop(seconds, stop_check=None, seq=None, sys_logger=None, step=0.2):
    end_time = time.monotonic() + max(0, seconds)
    while time.monotonic() < end_time:
        if stop_check and stop_check():
            if sys_logger:
                sys_logger.info(f'窗口序号={seq} 收到停止信号，正在中断窗口准备...')
            raise RpaError(f'窗口序号={seq} 任务被用户取消', error_type=RPA_ERROR_CANCELLED)
        time.sleep(min(step, max(0, end_time - time.monotonic())))


def get_default_browser_args():
    return list(DEFAULT_BROWSER_ARGS)


def get_browser_scale_factor(browser_args=None):
    if not browser_args:
        return 1.0
    prefix = '--force-device-scale-factor='
    for arg in browser_args:
        text = str(arg).strip()
        if text.startswith(prefix):
            try:
                scale = float(text[len(prefix):])
                return scale if scale > 0 else 1.0
            except (TypeError, ValueError):
                return 1.0
    return 1.0


def _has_navigated_page(page) -> bool:
    try:
        current_url = getattr(page, 'url', '')
        if not isinstance(current_url, str):
            return False
        normalized = current_url.strip().lower()
        if not normalized or normalized in {'about:blank', 'chrome://newtab', 'chrome://newtab/'}:
            return False
        return not normalized.startswith(('chrome-error://', 'chrome://interstitials/', 'data:'))
    except Exception:
        return False


def _disconnect_browser(browser):
    if browser is None:
        return
    try:
        all_drivers = getattr(browser, '_all_drivers', {}) or {}
        drivers = []
        for driver_group in list(all_drivers.values()):
            if isinstance(driver_group, (set, list, tuple)):
                drivers.extend(driver_group)
            elif driver_group is not None:
                drivers.append(driver_group)
        for driver in drivers:
            disconnect = getattr(driver, '_stop', None) or getattr(driver, 'stop', None)
            if disconnect:
                disconnect()
        driver = getattr(browser, '_driver', None)
        if driver is not None:
            disconnect = getattr(driver, '_stop', None) or getattr(driver, 'stop', None)
            if disconnect:
                disconnect()
    except Exception:
        pass  # Original suppresses disconnect failures and does not quit browser.


class BrowserStopMonitor:
    def __init__(self, browser, *, stop_check=None, seq=None, sys_logger=None):
        self.browser = browser
        self.stop_check = stop_check
        self.seq = seq
        self.sys_logger = sys_logger
        self._finished = threading.Event()
        self._stopped = threading.Event()
        self._thread = None

    @property
    def was_stopped(self):
        return self._stopped.is_set()

    def start(self):
        if not self.stop_check:
            return self
        self._thread = threading.Thread(target=self._watch,
                                        name=f'rpa-browser-stop-{self.seq or "unknown"}', daemon=True)
        self._thread.start()
        return self

    def _watch(self):
        while not self._finished.wait(BROWSER_SETUP_POLL_SECONDS):
            try:
                stopped = bool(self.stop_check())
            except Exception as exc:
                if self.sys_logger:
                    self.sys_logger.debug(f'窗口序号={self.seq} 检查停止信号异常：{exc}')
                stopped = False
            if not stopped:
                continue
            self._stopped.set()
            if self.sys_logger:
                self.sys_logger.info(f'窗口序号={self.seq} 收到停止信号，断开自动化连接并保留比特浏览器窗口')
            _disconnect_browser(self.browser)
            return

    def close(self):
        self._finished.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=BROWSER_SETUP_POLL_SECONDS + 0.1)


def _run_with_timeout(operation, timeout, *, stop_check=None, cancel_cleanup=None,
                      seq=None, sys_logger=None, description='浏览器准备'):
    result_queue = Queue(maxsize=1)
    cancel_event = threading.Event()
    if sys_logger:
        sys_logger.debug(f'窗口序号={seq} {description}开始，超时上限={float(timeout):g}秒，'
                         f'停止检查间隔={BROWSER_SETUP_POLL_SECONDS:g}秒')

    def worker():
        try:
            value = operation(cancel_event)
        except BaseException as exc:
            if sys_logger:
                sys_logger.debug(f'窗口序号={seq} {description}调用异常：{exc}')
            try:
                result_queue.put_nowait((False, exc))
            except Exception:
                pass
            return
        if cancel_event.is_set():
            if cancel_cleanup:
                cancel_cleanup(value)
            return
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} {description}调用返回，准备交付执行线程')
        try:
            result_queue.put_nowait((True, value))
        except Exception:
            if cancel_cleanup:
                cancel_cleanup(value)

    thread = threading.Thread(target=worker, name=f'rpa-{description}-{seq or "unknown"}', daemon=True)
    thread.start()
    deadline = time.monotonic() + max(0.1, float(timeout))
    while True:
        if stop_check and stop_check():
            cancel_event.set()
            if cancel_cleanup:
                cancel_cleanup(None)
            if sys_logger:
                sys_logger.info(f'窗口序号={seq} 收到停止信号，正在中断{description}...')
            raise RpaError(f'窗口序号={seq} 任务被用户取消', error_type=RPA_ERROR_CANCELLED)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            cancel_event.set()
            if cancel_cleanup:
                cancel_cleanup(None)
            if sys_logger:
                sys_logger.warning(f'窗口序号={seq} {description}超时（{float(timeout):g}秒），跳过该窗口')
            raise TimeoutError(f'窗口序号={seq} {description}超时（{float(timeout):g}秒），窗口可能仍在加载')
        try:
            ok, value = result_queue.get(timeout=min(BROWSER_SETUP_POLL_SECONDS, remaining))
        except Empty:
            continue
        if ok:
            return value
        raise value


def launch_or_reuse_window_cancellable(sys_logger, seq, api_port, *, browser_args=None,
                                       window_info=None, stop_check=None,
                                       timeout=BROWSER_SETUP_TIMEOUT_SECONDS, return_window_info=False):
    def launch(_cancel_event):
        info = window_info or find_window_by_seq(sys_logger, int(seq), int(api_port))
        if not info:
            raise RuntimeError(f'窗口序号={seq} 未找到该窗口，请检查比特浏览器窗口序号配置')
        ws_url = launch_or_reuse_window(sys_logger, int(seq), int(api_port),
                                        browser_args=browser_args, window_info=info)
        return (ws_url, info) if return_window_info else ws_url
    return _run_with_timeout(launch, timeout, stop_check=stop_check, seq=seq,
                             sys_logger=sys_logger, description='比特浏览器窗口启动或复用')


def prepare_browser_page(ws_url, target_url=None, *, stop_check=None, seq=None, sys_logger=None,
                          timeout=BROWSER_SETUP_TIMEOUT_SECONDS, close_other_tabs=False,
                          return_page_state=False):
    holder = {}

    def setup(cancel_event):
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 开始建立浏览器接管连接（目标页面={target_url or "未指定"}）')
        browser = Chromium(ws_url)
        holder['browser'] = browser
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 浏览器接管连接已建立')
        page_state = {'created_new_tab': False, 'target_url_opened': False}
        if cancel_event.is_set():
            _disconnect_browser(browser)
            raise TimeoutError('浏览器接管已取消')
        if target_url:
            if sys_logger:
                sys_logger.debug(f'窗口序号={seq} 查找或创建目标标签页：{target_url}')
            try:
                page = browser.get_tab(url=target_url)
                if sys_logger:
                    sys_logger.debug(f'窗口序号={seq} 已找到目标标签页')
            except Exception:
                if sys_logger:
                    sys_logger.debug(f'窗口序号={seq} 未找到目标标签页，开始新建并打开目标页面')
                page = browser.new_tab(target_url)
                page_state['created_new_tab'] = True
                page_state['target_url_opened'] = _has_navigated_page(page)
                if sys_logger:
                    sys_logger.debug(f"窗口序号={seq} 新标签页创建完成，目标页面已打开={page_state['target_url_opened']}")
        else:
            if sys_logger:
                sys_logger.debug(f'窗口序号={seq} 获取当前最新标签页')
            page = browser.latest_tab
            if page is None:
                if sys_logger:
                    sys_logger.debug(f'窗口序号={seq} 当前没有标签页，创建空白标签页')
                page = browser.new_tab()
                page_state['created_new_tab'] = True
            elif sys_logger:
                sys_logger.debug(f'窗口序号={seq} 已取得当前最新标签页')
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 激活养号工作标签页')
        page.set.activate()
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 工作标签页已激活')
        # Original deliberately ignores this flag and retains other tabs.
        if close_other_tabs and sys_logger:
            sys_logger.debug(f'窗口序号={seq} 跳过关闭其他标签页，仅使用当前目标页面')
        if cancel_event.is_set():
            raise TimeoutError('浏览器接管已取消')
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} 浏览器标签页准备完成')
        if return_page_state:
            return browser, page, page_state
        return browser, page

    def cleanup(value):
        browser = holder.get('browser')
        if browser is None and isinstance(value, tuple):
            browser = value[0]
        _disconnect_browser(browser)

    return _run_with_timeout(setup, timeout, stop_check=stop_check, cancel_cleanup=cleanup,
                             seq=seq, sys_logger=sys_logger, description='浏览器接管')


def _slot_for_browser_scale(slot, browser_scale_factor):
    scale = browser_scale_factor if browser_scale_factor and browser_scale_factor > 0 else 1.0
    adjusted = dict(slot)
    adjusted['x'] = int(round(float(slot['x']) / scale))
    adjusted['y'] = int(round(float(slot['y']) / scale))
    adjusted['width'] = max(1, int(round(float(slot['visible_width']) / scale)))
    adjusted['height'] = max(1, int(round(float(slot['visible_height']) / scale)))
    adjusted['browser_scale_factor'] = scale
    return adjusted


def build_window_slots(screen_w, screen_h, rows, cols, space_x=0, space_y=0, browser_scale_factor=1.0):
    browser_scale_factor = browser_scale_factor if browser_scale_factor and browser_scale_factor > 0 else 1.0
    usable_w = screen_w - space_x * (cols - 1)
    usable_h = screen_h - space_y * (rows - 1)
    if usable_w <= 0 or usable_h <= 0:
        raise ValueError('屏幕太小，无法容纳指定行列和间距')
    visible_win_w = usable_w // cols
    visible_win_h = usable_h // rows
    win_w = max(1, int(round(visible_win_w / browser_scale_factor)))
    win_h = max(1, int(round(visible_win_h / browser_scale_factor)))
    size_mode = 'scale_adjusted'
    slots = []
    for row in range(rows):
        for col in range(cols):
            slots.append(dict(index=len(slots), x=col * (visible_win_w + space_x),
                              y=row * (visible_win_h + space_y), width=win_w, height=win_h,
                              visible_width=visible_win_w, visible_height=visible_win_h,
                              size_mode=size_mode))
    return slots, win_w, win_h


def build_balanced_window_slots(screen_w, screen_h, rows, cols, slot_count,
                                 space_x=0, space_y=0, browser_scale_factor=1.0):
    base_slots, win_w, win_h = build_window_slots(screen_w, screen_h, rows, cols, space_x, space_y, browser_scale_factor)
    slot_count = max(1, int(slot_count or len(base_slots)))
    slots_per_layer = len(base_slots)
    balanced_slots = []
    remaining = slot_count
    layer = 1
    while remaining > 0:
        layer_count = min(remaining, slots_per_layer)
        for base_index in range(layer_count):
            base_slot = base_slots[base_index]
            row = base_index // cols
            col = base_index % cols
            balanced_slots.append(dict(index=len(balanced_slots), base_index=base_slot['index'],
                                       layer=layer, x=base_slot['x'], y=base_slot['y'],
                                       width=win_w, height=win_h,
                                       visible_width=base_slot['visible_width'],
                                       visible_height=base_slot['visible_height'],
                                       size_mode=base_slot.get('size_mode', 'scale_adjusted')))
        remaining -= layer_count
        layer += 1
    return balanced_slots, win_w, win_h


def arrange_window_to_slot(sys_logger, browser_api_port, bitbrowser_id, slot):
    payload = dict(type='box', startX=slot['x'], startY=slot['y'], width=slot['width'],
                   height=slot['height'], col=1, spaceX=0, spaceY=0, orderBy='asc', ids=[bitbrowser_id])
    arrange_bitbrowser_windows(sys_logger, browser_api_port, payload)


def set_window_state(api_port, bitbrowser_id, action, seq=None, sys_logger=None, stop_check=None):
    if action == '关闭':
        success = close_bitbrowser_window(sys_logger, api_port, bitbrowser_id)
        if success:
            sys_logger.debug(f'窗口序号={seq} 关闭窗口ID={bitbrowser_id} 完成')
        return success
    if action == '保持不变':
        sys_logger.debug(f'窗口序号={seq} 保持窗口ID={bitbrowser_id} 完成')
        return True
    if action not in ('最小化', '恢复'):
        raise ValueError(f'不支持的 AFTER_ACTION: {action}')
    try:
        debug_ports = get_debug_ports(api_port, sys_logger=sys_logger)
        if bitbrowser_id not in debug_ports:
            sys_logger.error(f'窗口序号={seq} 未找到窗口ID={bitbrowser_id} 的调试端口映射')
            return False
        debug_port = int(debug_ports[bitbrowser_id])
        pid = None
        for retry in range(3):
            pid = get_pid_by_port(debug_port, sys_logger=sys_logger)
            if pid:
                break
            if retry < 2:
                _sleep_with_stop(0.3, stop_check=stop_check, seq=seq, sys_logger=sys_logger)
        if not pid:
            sys_logger.error(f'窗口序号={seq} 未找到窗口ID={bitbrowser_id} 的进程PID（调试端口: {debug_port}）')
            return False
        try:
            process = psutil.Process(pid)
            if not process.is_running():
                sys_logger.error(f'窗口序号={seq} PID={pid} 的进程已终止')
                return False
            sys_logger.debug(f'窗口序号={seq} PID={pid} 进程状态: {process.status()}')
        except psutil.NoSuchProcess:
            sys_logger.error(f'窗口序号={seq} PID={pid} 的进程不存在')
            return False
        operation = minimize_window_by_pid if action == '最小化' else restore_window_by_pid
        success = operation(pid, seq=seq, sys_logger=sys_logger, stop_check=stop_check)
        (sys_logger.debug if success else sys_logger.warning)(f'窗口序号={seq} {action}窗口ID={bitbrowser_id} {"完成" if success else "可能失败"}')
        return success
    except Exception as e:
        # Original catches cancellation too; preserved for fidelity.
        sys_logger.debug(f'窗口序号={seq} {action}窗口原始异常: {e}')
        sys_logger.error(f'窗口序号={seq} {action}窗口失败')
        return False


def get_pid_by_port(port, sys_logger=None):
    for conn in psutil.net_connections(kind='inet'):
        if conn.laddr.port == port and conn.status == psutil.CONN_LISTEN:
            return conn.pid
    for conn in psutil.net_connections(kind='inet'):
        if hasattr(conn.laddr, 'port') and conn.laddr.port == port:
            if conn.status in (psutil.CONN_ESTABLISHED, psutil.CONN_LISTEN):
                return conn.pid
    for conn in psutil.net_connections(kind='inet'):
        if hasattr(conn.laddr, 'port') and conn.laddr.port == port:
            return conn.pid
    return None


def _wait_for_minimized_state(hwnd, minimized, timeout, stop_check=None, seq=None, sys_logger=None):
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if not win32gui.IsWindow(hwnd):
            return False
        if bool(win32gui.IsIconic(hwnd)) == minimized:
            return True
        if time.monotonic() >= deadline:
            return False
        _sleep_with_stop(0.1, stop_check=stop_check, seq=seq, sys_logger=sys_logger, step=0.1)


def _show_window_async(hwnd, command):
    try:
        show_window_async = ctypes.windll.user32.ShowWindowAsyncW
        show_window_async.argtypes = (ctypes.c_void_p, ctypes.c_int)
        show_window_async.restype = ctypes.c_bool
        return bool(show_window_async(ctypes.c_void_p(hwnd), command))
    except Exception:
        return win32gui.ShowWindow(hwnd, command)


def _set_window_placement_state(hwnd, command, sys_logger=None, pid=None):
    try:
        placement = list(win32gui.GetWindowPlacement(hwnd))
        placement[1] = command
        win32gui.SetWindowPlacement(hwnd, tuple(placement))
        return True
    except Exception as e:
        if sys_logger:
            sys_logger.warning(f'PID={pid} HWND={hwnd} 设置窗口状态失败：{e}')
        return False


def minimize_window_by_pid(target_pid, seq=None, sys_logger=None, stop_check=None, hwnd=None):
    try:
        hwnd = hwnd or find_main_window_by_pid(target_pid, sys_logger=sys_logger)
        if not hwnd:
            if sys_logger:
                sys_logger.warning(f'窗口序号={seq} PID={target_pid} 未找到 Chromium 主窗口，无法最小化')
            return False
        if win32gui.IsIconic(hwnd):
            return True
        _show_window_async(hwnd, win32con.SW_MINIMIZE)
        if not _wait_for_minimized_state(hwnd, True, 1.5, stop_check=stop_check, seq=seq, sys_logger=sys_logger):
            if sys_logger:
                sys_logger.warning(f'窗口序号={seq} 普通最小化未生效，尝试系统命令')
            win32gui.PostMessage(hwnd, win32con.WM_SYSCOMMAND, win32con.SC_MINIMIZE, 0)
        if not _wait_for_minimized_state(hwnd, True, 1.0, stop_check=stop_check, seq=seq, sys_logger=sys_logger):
            _set_window_placement_state(hwnd, win32con.SW_SHOWMINIMIZED, sys_logger=sys_logger, pid=target_pid)
        if not _wait_for_minimized_state(hwnd, True, 0.8, stop_check=stop_check, seq=seq, sys_logger=sys_logger):
            win32gui.ShowWindow(hwnd, win32con.SW_FORCEMINIMIZE)
        success = _wait_for_minimized_state(hwnd, True, 1.0, stop_check=stop_check, seq=seq, sys_logger=sys_logger)
        if success:
            _sleep_with_stop(0.25, stop_check=stop_check, seq=seq, sys_logger=sys_logger, step=0.1)
            success = bool(win32gui.IsWindow(hwnd) and win32gui.IsIconic(hwnd))
        if sys_logger:
            (sys_logger.debug if success else sys_logger.error)(f'窗口序号={seq} PID={target_pid} HWND={hwnd} 最小化{"成功" if success else "失败"}')
        return success
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} PID={target_pid} 最小化窗口原始异常: {e}')
            sys_logger.error(f'窗口序号={seq} 最小化窗口失败')
        return False


def _normal_window_area(hwnd):
    try:
        left, top, right, bottom = win32gui.GetWindowPlacement(hwnd)[4]
    except Exception:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    return max(0, right - left) * max(0, bottom - top)


def find_main_window_by_pid(target_pid, sys_logger=None):
    candidates = []

    def callback(hwnd, extra):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid != target_pid:
                return True
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
            if not style & win32con.WS_CAPTION:
                return True
            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if ex_style & win32con.WS_EX_TOOLWINDOW:
                return True
            class_name = win32gui.GetClassName(hwnd)
            owner = win32gui.GetWindow(hwnd, win32con.GW_OWNER)
            area = _normal_window_area(hwnd)
            title = win32gui.GetWindowText(hwnd).strip()
            score = area
            if class_name == CHROMIUM_WINDOW_CLASS:
                score += 1000000000000
            if not owner:
                score += 100000000000
            if title:
                score += 10000000000
            minimized = bool(win32gui.IsIconic(hwnd))
            if not minimized:
                score += 500000000000
            candidates.append((score, hwnd, class_name, area, minimized))
            return True
        except Exception:
            return True

    try:
        win32gui.EnumWindows(callback, None)
    except Exception:
        pass
    if not candidates:
        return 0
    _, hwnd, class_name, area, minimized = max(candidates, key=lambda item: item[0])
    if sys_logger:
        sys_logger.debug(f'PID={target_pid} 选定主窗口 HWND={hwnd} class={class_name} area={area} minimized={minimized}')
    return hwnd


def is_window_minimized(target_pid, sys_logger=None):
    hwnd = find_main_window_by_pid(target_pid, sys_logger=sys_logger)
    return False if hwnd == 0 else win32gui.IsIconic(hwnd)


def _activate_window(hwnd, sys_logger=None, pid=None):
    try:
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'PID={pid} HWND={hwnd} 前台激活受限，继续执行：{e}')


def _force_window_redraw(hwnd, sys_logger=None, pid=None):
    try:
        flags = (win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOZORDER |
                 win32con.SWP_NOACTIVATE | win32con.SWP_FRAMECHANGED)
        win32gui.SetWindowPos(hwnd, 0, 0, 0, 0, 0, flags)
        redraw_flags = win32con.RDW_INVALIDATE | win32con.RDW_UPDATENOW | win32con.RDW_ALLCHILDREN | win32con.RDW_FRAME
        win32gui.RedrawWindow(hwnd, None, None, redraw_flags)
        win32gui.InvalidateRect(hwnd, None, False)
        win32gui.UpdateWindow(hwnd)
        try:
            ctypes.windll.dwmapi.DwmFlush()
        except Exception:
            pass
        return True
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'PID={pid} HWND={hwnd} 强制重绘未完全执行：{e}')
        return False


def _wait_for_visible_window(hwnd, timeout=2.0, stop_check=None, sys_logger=None):
    deadline = time.monotonic() + max(0.0, timeout)
    stable_checks = 0
    while time.monotonic() <= deadline:
        try:
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            ready = (win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd) and
                     not win32gui.IsIconic(hwnd) and right - left >= 100 and bottom - top >= 100)
        except Exception:
            ready = False
        stable_checks = stable_checks + 1 if ready else 0
        if stable_checks >= 3:
            return True
        _sleep_with_stop(0.1, stop_check=stop_check, sys_logger=sys_logger, step=0.1)
    return False


def _wake_chromium_rendering(ws_url, sys_logger=None, bitbrowser_id=None):
    if not ws_url:
        return False
    try:
        browser = Chromium(ws_url)
        tab = browser.latest_tab
        tab.set.activate()
        tab.run_cdp('Page.bringToFront')
        try:
            tab.run_cdp('Page.setWebLifecycleState', state='active')
        except Exception as lifecycle_error:
            if sys_logger:
                sys_logger.debug(f'窗口ID={bitbrowser_id} 当前内核不支持生命周期激活：{lifecycle_error}')
        try:
            tab.run_js("window.dispatchEvent(new Event('resize'));document.documentElement.getBoundingClientRect();")
        except Exception as reflow_error:
            if sys_logger:
                sys_logger.debug(f'窗口ID={bitbrowser_id} 页面重排触发失败：{reflow_error}')
        screenshot = tab.get_screenshot(as_bytes='png')
        success = bool(screenshot)
        if sys_logger:
            sys_logger.debug(f'窗口ID={bitbrowser_id} Chromium渲染唤醒{"完成" if success else "未返回画面"}')
        return success
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'窗口ID={bitbrowser_id} Chromium渲染唤醒失败，继续Win32重绘：{e}')
        return False


def restore_window_by_pid(target_pid, seq=None, sys_logger=None, stop_check=None, hwnd=None):
    try:
        hwnd = hwnd or find_main_window_by_pid(target_pid, sys_logger=sys_logger)
        if not hwnd:
            if sys_logger:
                sys_logger.warning(f'窗口序号={seq} PID={target_pid} 未找到 Chromium 主窗口，无法恢复')
            return False
        if not win32gui.IsIconic(hwnd):
            _activate_window(hwnd, sys_logger=sys_logger, pid=target_pid)
            _force_window_redraw(hwnd, sys_logger=sys_logger, pid=target_pid)
            return True
        _show_window_async(hwnd, win32con.SW_RESTORE)
        if not _wait_for_minimized_state(hwnd, False, 1.5, stop_check=stop_check, seq=seq, sys_logger=sys_logger):
            _set_window_placement_state(hwnd, win32con.SW_SHOWNORMAL, sys_logger=sys_logger, pid=target_pid)
            _show_window_async(hwnd, win32con.SW_SHOW)
            _show_window_async(hwnd, win32con.SW_RESTORE)
        if not _wait_for_minimized_state(hwnd, False, 1.0, stop_check=stop_check, seq=seq, sys_logger=sys_logger):
            if sys_logger:
                sys_logger.error(f'窗口序号={seq} PID={target_pid} HWND={hwnd} 恢复失败，窗口仍是最小化状态；请检查比特浏览器与本工具是否使用相同的管理员权限运行')
            return False
        _activate_window(hwnd, sys_logger=sys_logger, pid=target_pid)
        _force_window_redraw(hwnd, sys_logger=sys_logger, pid=target_pid)
        visible = _wait_for_visible_window(hwnd, stop_check=stop_check, sys_logger=sys_logger)
        if sys_logger:
            (sys_logger.debug if visible else sys_logger.warning)(f'窗口序号={seq} PID={target_pid} HWND={hwnd} {"恢复并稳定可见" if visible else "已恢复但可见客户区尚未稳定"}')
        return visible
    except Exception as e:
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} PID={target_pid} 恢复窗口原始异常: {e}')
            sys_logger.error(f'窗口序号={seq} 恢复窗口失败')
        return False


def restore_window_if_minimized(target_pid, seq=None, sys_logger=None, stop_check=None, hwnd=None):
    hwnd = hwnd or find_main_window_by_pid(target_pid, sys_logger=sys_logger)
    if not hwnd:
        return False
    if not win32gui.IsIconic(hwnd):
        if sys_logger:
            sys_logger.debug(f'窗口序号={seq} PID={target_pid} 未最小化，跳过恢复')
        return False
    return restore_window_by_pid(target_pid, seq=seq, sys_logger=sys_logger, stop_check=stop_check, hwnd=hwnd)


def _restore_minimized_browser_window(sys_logger, debug_ports, bitbrowser_id, stop_check=None):
    debug_port = debug_ports.get(bitbrowser_id)
    if not debug_port:
        return None
    pid = get_pid_by_port(int(debug_port), sys_logger)
    if not pid:
        return None
    hwnd = find_main_window_by_pid(pid, sys_logger=sys_logger)
    if not hwnd or not win32gui.IsIconic(hwnd):
        return None
    restored = restore_window_by_pid(pid, sys_logger=sys_logger, stop_check=stop_check, hwnd=hwnd)
    return pid, hwnd, restored


def _restore_minimized_browser_windows(sys_logger, browser_api_port, bitbrowser_ids, stop_check=None):
    restored = {}
    try:
        debug_ports = get_debug_ports(browser_api_port, sys_logger)
    except Exception as e:
        sys_logger.debug(f'获取浏览器调试端口原始异常: {e}')
        sys_logger.error('获取浏览器窗口连接信息失败')
        return restored
    for bitbrowser_id in bitbrowser_ids:
        try:
            restored_window = _restore_minimized_browser_window(sys_logger, debug_ports, bitbrowser_id, stop_check=stop_check)
            if restored_window:
                pid, hwnd, restored_ok = restored_window
                restored[bitbrowser_id] = (pid, hwnd)
                if restored_ok:
                    _sleep_with_stop(RESTORED_WINDOW_SETTLE_SECONDS, stop_check=stop_check, sys_logger=sys_logger)
        except Exception as e:
            sys_logger.debug(f'恢复窗口 {bitbrowser_id} 原始异常: {e}')
            sys_logger.error(f'恢复窗口 {bitbrowser_id} 失败')
    if restored:
        sys_logger.debug(f'已标记并处理 {len(restored)} 个最小化窗口')
    return restored


def _finish_restored_browser_redraw(sys_logger, restored_windows, browser_ws_urls=None, stop_check=None):
    browser_ws_urls = browser_ws_urls or {}
    for bitbrowser_id, (pid, hwnd) in restored_windows.items():
        if not win32gui.IsWindow(hwnd):
            sys_logger.warning(f'窗口ID={bitbrowser_id} PID={pid} 的句柄已失效，跳过重绘')
            continue
        rendering_awake = _wake_chromium_rendering(browser_ws_urls.get(bitbrowser_id), sys_logger=sys_logger, bitbrowser_id=bitbrowser_id)
        if not rendering_awake:
            sys_logger.warning(f'窗口ID={bitbrowser_id} 未确认 Chromium 渲染帧，继续执行 Win32 重绘')
        _force_window_redraw(hwnd, sys_logger=sys_logger, pid=pid)
        _wait_for_visible_window(hwnd, stop_check=stop_check, sys_logger=sys_logger)


def run_rpa_on_window(seq, ws_url, window_index, total, api_port, typing_speed,
                      after_action, bitbrowser_id, target_url, execute_function,
                      sys_logger=None, browser_args=None, stop_check=None,
                      window_size_log_callback=None, close_other_tabs=False, **kwargs):
    sys_logger = sys_logger or logging.getLogger('DSTool-rpa')
    browser = None
    stop_monitor = None
    try:
        try:
            attached = prepare_browser_page(ws_url, target_url, stop_check=stop_check, seq=seq,
                sys_logger=sys_logger, close_other_tabs=close_other_tabs, return_page_state=True)
            if len(attached) == 3:
                browser, page, page_state = attached
            else:
                browser, page = attached
                page_state = {}
            stop_monitor = BrowserStopMonitor(browser, stop_check=stop_check, seq=seq, sys_logger=sys_logger).start()
        except (RpaError, TimeoutError):
            raise
        except Exception as e:
            sys_logger.debug(f'获取对应标签页失败: {e}')
            raise RuntimeError(f'窗口序号={seq} 获取浏览器标签页失败') from e
        try:
            if target_url and not page_state.get('target_url_opened'):
                _inject_shadow_dom_open_script(page, seq=seq, sys_logger=sys_logger)
                navigation_ok = page.get(target_url, retry=3, interval=3, timeout=8)
                if navigation_ok is False:
                    raise RuntimeError(f'窗口序号={seq} 页面导航返回失败')
        except Exception as e:
            error_msg = str(e)
            if 'ERR_ABORTED' in error_msg or 'frame was detached' in error_msg:
                try:
                    new_ws_url = launch_or_reuse_window_cancellable(sys_logger, seq, api_port,
                        browser_args=browser_args, stop_check=stop_check)
                    if not new_ws_url:
                        raise RuntimeError(f'窗口序号={seq} 重新打开窗口失败')
                    attached = prepare_browser_page(new_ws_url, target_url, stop_check=stop_check,
                        seq=seq, sys_logger=sys_logger, close_other_tabs=close_other_tabs, return_page_state=True)
                    if len(attached) == 3:
                        browser, page, page_state = attached
                    else:
                        browser, page = attached
                        page_state = {}
                    if stop_monitor:
                        stop_monitor.close()
                    stop_monitor = BrowserStopMonitor(browser, stop_check=stop_check, seq=seq, sys_logger=sys_logger).start()
                    if target_url and not page_state.get('target_url_opened'):
                        _inject_shadow_dom_open_script(page, seq=seq, sys_logger=sys_logger)
                        navigation_ok = page.get(target_url, retry=3, interval=3, timeout=8)
                        if navigation_ok is False:
                            raise RuntimeError(f'窗口序号={seq} 页面导航返回失败')
                except Exception as reopen_error:
                    if isinstance(reopen_error, (RpaError, TimeoutError)):
                        raise
                    sys_logger.debug(f'窗口序号={seq} 重新打开窗口失败: {reopen_error}')
                    raise RuntimeError(f'窗口序号={seq} 浏览器窗口已关闭且重新打开失败，请检查比特浏览器状态')
            else:
                raise RuntimeError(f'窗口序号={seq} 页面加载失败')
        sys_logger.debug(f'窗口序号={seq} 刷新前的page.url:{page.url}')
        try:
            chuangkuo_size = page.run_js(WINDOW_SIZE_SCRIPT)
            if window_size_log_callback:
                window_size_log_callback(seq, chuangkuo_size)
            else:
                sys_logger.info(f"[窗口 {seq}] 窗口尺寸｜可见区域 {chuangkuo_size['iwidth']}x{chuangkuo_size['iheight']}｜整个窗口 {chuangkuo_size['owidth']}x{chuangkuo_size['oheight']}")
        except Exception as e:
            sys_logger.debug(f'获取窗口尺寸原始异常: {e}')
            sys_logger.error('获取浏览器窗口尺寸失败')
        execution_result = execute_function(page, seq=seq, **kwargs)
        if not isinstance(execution_result, dict):
            execution_result = {'status': 'success'}
        if execution_result.get('status') == 'success' and after_action:
            set_window_state(api_port, bitbrowser_id, after_action, seq=seq, sys_logger=sys_logger, stop_check=stop_check)
        result = {'seq': seq}
        result.update(execution_result)
        return result
    except Exception as e:
        stopped = bool(stop_monitor and stop_monitor.was_stopped)
        if not stopped and stop_check:
            try:
                stopped = bool(stop_check())
            except Exception:
                stopped = False
        error_type = RPA_ERROR_CANCELLED if stopped else classify_rpa_error(e)
        sys_logger.debug(f'线程 {window_index}/{total} 窗口序号={seq} 原始异常: {e}')
        if error_type != RPA_ERROR_CANCELLED:
            sys_logger.error(f'线程 {window_index}/{total}: 窗口序号={seq} 执行失败')
        return dict(seq=seq, status='cancelled' if error_type == RPA_ERROR_CANCELLED else 'failed',
                    error=f'{e}', error_type=error_type)
    finally:
        if stop_monitor:
            stop_monitor.close()




def arrange_windows_grid(sys_logger, browser_api_port, screen_w, screen_h, rows, cols,
                         space_x=0, space_y=0, bitbrowser_ids=None, browser_scale_factor=1.0, stop_check=None):
    try:
        slots, win_w, win_h = build_window_slots(screen_w, screen_h, rows, cols,
                                               space_x, space_y, browser_scale_factor)
    except ValueError:
        sys_logger.error('屏幕太小，无法容纳指定行列和间距')
        sys.exit(1)
    visible_win_w, visible_win_h = slots[0]['visible_width'], slots[0]['visible_height']
    if visible_win_w < 710 or visible_win_h < 450:
        sys_logger.warning(f'窗口布局提醒｜可见尺寸 {visible_win_w}x{visible_win_h} 低于建议值 710x450，仍继续执行')
    payload = dict(type='box', startX=0, startY=0, width=win_w, height=win_h,
                   col=cols, spaceX=space_x, spaceY=space_y, orderBy='asc')
    if bitbrowser_ids is not None:
        payload['ids'] = bitbrowser_ids
    restored_windows = {}
    if bitbrowser_ids:
        restored_windows = _restore_minimized_browser_windows(sys_logger, browser_api_port,
                                                              bitbrowser_ids, stop_check=stop_check)
    arrange_bitbrowser_windows(sys_logger, browser_api_port, payload)
    if restored_windows:
        _finish_restored_browser_redraw(sys_logger, restored_windows, stop_check=stop_check)
    return win_w, win_h






def init():
    pass




# Original JS constant extracted without executing code.
WINDOW_SIZE_SCRIPT = '\n                function() {\n                    /*  获取窗口内尺寸*/\n                    const iwindowWidth = window.innerWidth;\n                    const iwindowHeight = window.innerHeight;\n                    /*  获取整个窗口尺寸*/\n                    const owindowWidth = window.outerWidth;\n                    const owindowHeight = window.outerHeight;\n                    return { iwidth: iwindowWidth, iheight: iwindowHeight, owidth: owindowWidth, oheight: owindowHeight };\n                }\n            '
