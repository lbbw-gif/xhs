"""Reconstructed original helpers, including both input paths. Untested.

Clipboard operations must only be exercised after explicit test authorization.
"""
import os
import random
import sys
import threading
import time
from DrissionPage.common import Actions
import pyperclip
from .rpa_error_types import (
    RPA_ERROR_CANCELLED, RPA_ERROR_ELEMENT_NOT_FOUND, RPA_ERROR_LABELS,
    RPA_ERROR_LOGIN_REQUIRED, RPA_ERROR_PUBLISH_FAILED, RPA_ERROR_TIMEOUT,
    RPA_ERROR_UNKNOWN, RPA_ERROR_UPLOAD_TIMEOUT, RPA_ERROR_WINDOW,
)
from .rpa_error_utils import RpaError, classify_rpa_error, format_playwright_error

clipboard_lock = threading.Lock()


def _raise_if_stopped(stop_check):
    if stop_check and stop_check():
        raise RpaError('任务被用户取消', error_type=RPA_ERROR_CANCELLED)


def _sleep_with_stop(seconds, stop_check=None, step=0.2):
    end_time = time.monotonic() + max(0, seconds)
    while time.monotonic() < end_time:
        _raise_if_stopped(stop_check)
        time.sleep(min(step, max(0, end_time - time.monotonic())))
    _raise_if_stopped(stop_check)


def human_sleep(min_s=None, max_s=None, stop_check=None):
    if min_s is None or max_s is None:
        s = random.uniform(0.7, 3.2)
    else:
        s = random.uniform(min_s, max_s)
    _sleep_with_stop(s, stop_check=stop_check)


def retry_with_wait(seq=None, max_attempts=3, wait_time=6, condition_check=None,
                    sys_logger=None, stop_check=None):
    def decorator(func):
        def wrapper(*args, **kwargs):
            last_exception = None

            def wait_before_retry():
                try:
                    _sleep_with_stop(wait_time, stop_check=stop_check, step=0.5)
                except RpaError:
                    if sys_logger:
                        sys_logger.debug(f'窗口序号={seq} 等待重试期间收到停止信号')
                    raise RpaError(f'窗口序号={seq} 任务被用户取消', error_type=RPA_ERROR_CANCELLED)

            for attempt in range(max_attempts):
                if stop_check and stop_check():
                    if sys_logger:
                        sys_logger.debug(f'窗口序号={seq} 收到停止信号，中断重试')
                    raise RpaError(f'窗口序号={seq} 任务被用户取消', error_type=RPA_ERROR_CANCELLED)
                try:
                    result = func(*args, **kwargs)
                    if condition_check is not None:
                        if condition_check(result):
                            return result
                        if sys_logger:
                            sys_logger.warning(f'窗口序号={seq} 第 {attempt + 1} 次尝试未满足条件，等待 {wait_time} 秒后重试...')
                        wait_before_retry()
                        last_exception = RuntimeError(f'窗口序号={seq} 条件未满足，第 {attempt + 1} 次尝试失败')
                        continue
                    return result
                except RpaError as e:
                    if e.error_type == RPA_ERROR_CANCELLED:
                        raise
                    if sys_logger:
                        sys_logger.debug(f'窗口序号={seq} 第 {attempt + 1} 次重试原始异常: {e}')
                        sys_logger.warning(f'窗口序号={seq} 【最大尝试{max_attempts}次】第 {attempt + 1} 次页面操作失败，等待 {wait_time} 秒后重试...')
                    if attempt == max_attempts - 1:
                        raise e
                    last_exception = e
                    wait_before_retry()
                except Exception as e:
                    if sys_logger:
                        sys_logger.debug(f'窗口序号={seq} 第 {attempt + 1} 次重试原始异常: {e}')
                        sys_logger.warning(f'窗口序号={seq} 【最大尝试{max_attempts}次】第 {attempt + 1} 次页面操作失败，等待 {wait_time} 秒后重试...')
                    if attempt == max_attempts - 1:
                        raise e
                    last_exception = e
                    wait_before_retry()
            if last_exception:
                if sys_logger:
                    sys_logger.debug(f'窗口序号={seq} 所有重试原始异常: {last_exception}')
                    sys_logger.error(f'窗口序号={seq} 页面操作多次重试后仍失败')
                raise last_exception
        return wrapper
    return decorator


def parse_target_seq(target_seq):
    if target_seq is None:
        return []
    if isinstance(target_seq, int):
        return [target_seq]
    if isinstance(target_seq, list):
        return [int(x) for x in target_seq]
    if isinstance(target_seq, str):
        return [int(x.strip()) for x in target_seq.split(',') if x.strip()]
    raise ValueError(f'不支持的 TARGET_SEQ 类型: {type(target_seq)}')


def process_image_paths(image_path_str, seq=None, sys_logger=None, show_print=True):
    if not image_path_str:
        if show_print:
            sys_logger.error(f'窗口序号={seq} 图片路径为空')
        raise ValueError('图片路径不能为空')
    image_list = []
    for path in image_path_str.split(','):
        path = path.strip()
        if path and os.path.exists(path):
            image_list.append(path)
        elif show_print:
            sys_logger.warning(f'窗口序号={seq} ⚠️ 文件不存在，跳过: {path}')
    if not image_list:
        if show_print:
            sys_logger.error(f'窗口序号={seq} 没有有效图片路径')
        raise ValueError('没有有效图片路径')
    if show_print:
        sys_logger.debug(f'窗口序号={seq} 上传文件，实际共 {len(image_list)} 个文件')
        for i, img in enumerate(image_list, 1):
            sys_logger.debug(f'窗口序号={seq}   {i}. {img}')
    return image_list


def parse_product_spec_string(s: str) -> tuple[str, list[str]]:
    parts = s.split('>>>')
    product_id = parts[0].strip()
    spec_list = [p.strip() for p in parts[1:] if p.strip()]
    if not product_id:
        raise ValueError(f'❌ 商品ID为空: {s}')
    return product_id, spec_list


def parse_product_spec_int(s: str) -> tuple[str, list[int]]:
    parts = s.split('_')
    product_id = parts[0].strip()
    if not product_id:
        raise ValueError(f'❌ 商品ID为空: {s}')
    spec_indices = []
    for p in parts[1:]:
        p = p.strip()
        if not p:
            continue
        try:
            idx = int(p) - 1
            if idx < 0:
                raise ValueError('规格位置必须大于等于1')
            spec_indices.append(idx)
        except ValueError as e:
            raise ValueError(f"❌ 规格位置必须是数字: '{p}' - {e}")
    return product_id, spec_indices


def _paste_like_human(page, text, stop_check=None):
    with clipboard_lock:
        try:
            _raise_if_stopped(stop_check)
            actions = Actions(page)
            pyperclip.copy(text)
            actions.key_down('CTRL')
            actions.type('a')
            actions.key_up('CTRL')
            human_sleep(0.1, 0.3, stop_check=stop_check)
            _raise_if_stopped(stop_check)
            actions.key_down('CTRL')
            actions.type('v')
            actions.key_up('CTRL')
            human_sleep(0.5, 1.2, stop_check=stop_check)
        except RpaError:
            raise
        except Exception as e:
            raise RpaError('粘贴文本失败，请检查页面状态后重试', error_type=RPA_ERROR_UNKNOWN) from e


def _type_like_human(page, text, delay='50-60', stop_check=None):
    if '-' in delay:
        min_cpm, max_cpm = map(int, delay.split('-'))
    else:
        min_cpm = max_cpm = int(delay)
    min_delay_sec = 60.0 / max_cpm
    max_delay_sec = 60.0 / min_cpm
    actions = Actions(page)
    human_sleep(0.4, 0.8, stop_check=stop_check)
    for c in text:
        _raise_if_stopped(stop_check)
        actions.type(c)
        delay_sec = random.uniform(min_delay_sec, max_delay_sec)
        _sleep_with_stop(delay_sec, stop_check=stop_check)
        if random.random() < 0.05:
            _raise_if_stopped(stop_check)
            actions.key_down('Backspace').key_up('Backspace')
            delay_sec = random.uniform(min_delay_sec, max_delay_sec)
            _sleep_with_stop(delay_sec, stop_check=stop_check)
            actions.type(c)


def human_type(page, text, delay='180-220', force_typing=False, stop_check=None):
    if force_typing or len(text) <= 1:
        _type_like_human(page, text, delay, stop_check=stop_check)
    else:
        _paste_like_human(page, text, stop_check=stop_check)


def init():
    pass  # Original no-op.
