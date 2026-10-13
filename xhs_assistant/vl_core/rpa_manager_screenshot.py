"""Original screenshot policy reconstructed; use only project-local base_dir.

30-day PNG retention and 1 GiB capacity, nonrecursive. Cleanup deletes files.
No screenshots or cleanup were performed against real browser/account data.
"""
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

SCREENSHOT_RETENTION_DAYS = 30
SCREENSHOT_MAX_TOTAL_BYTES = 1073741824


def cleanup_old_screenshots(screenshot_dir, days_to_keep=SCREENSHOT_RETENTION_DAYS,
                            max_total_bytes=SCREENSHOT_MAX_TOTAL_BYTES,
                            sys_logger=None, cancel_event=None):
    directory = Path(screenshot_dir)
    result = dict(expired_deleted=0, capacity_deleted=0, bytes_freed=0)
    if not directory.is_dir():
        return result
    expire_time = time.time() - days_to_keep * 24 * 60 * 60
    retained_files = []
    try:
        entries = list(directory.iterdir())
    except OSError as exc:
        if sys_logger:
            sys_logger.warning(f'读取截图目录失败，已跳过清理: {exc}')
        return result
    for screenshot_path in entries:
        if cancel_event is not None and cancel_event.is_set():
            return result
        if screenshot_path.suffix.lower() != '.png' or not screenshot_path.is_file():
            continue
        try:
            file_stat = screenshot_path.stat()
        except OSError as exc:
            if sys_logger:
                sys_logger.warning(f'读取截图文件信息失败，已跳过: {screenshot_path} ({exc})')
            continue
        if file_stat.st_mtime < expire_time:
            try:
                screenshot_path.unlink()
                result['expired_deleted'] += 1
                result['bytes_freed'] += file_stat.st_size
            except OSError as exc:
                if sys_logger:
                    sys_logger.warning(f'删除过期截图失败，已跳过: {screenshot_path} ({exc})')
            continue
        retained_files.append((screenshot_path, file_stat.st_mtime, file_stat.st_size))
    total_bytes = sum(file_size for _, _, file_size in retained_files)
    if total_bytes > max_total_bytes:
        retained_files.sort(key=lambda item: item[1])
        for screenshot_path, _, file_size in retained_files:
            if cancel_event is not None and cancel_event.is_set():
                return result
            if total_bytes <= max_total_bytes:
                break
            try:
                screenshot_path.unlink()
                total_bytes -= file_size
                result['capacity_deleted'] += 1
                result['bytes_freed'] += file_size
            except OSError as exc:
                if sys_logger:
                    sys_logger.warning(f'删除超容量截图失败，已跳过: {screenshot_path} ({exc})')
    deleted_count = result['expired_deleted'] + result['capacity_deleted']
    if deleted_count and sys_logger:
        freed_mb = result['bytes_freed'] / 1048576
        sys_logger.info(f"截图清理完成: 过期 {result['expired_deleted']} 张，超容量 {result['capacity_deleted']} 张，释放 {freed_mb:.2f} MB")
    return result


class ScreenshotManager:
    def __init__(self, enabled=True, base_dir=None, sys_logger=None):
        self.enabled = enabled
        self.sys_logger = sys_logger
        self._capture_lock = threading.Lock()
        self._last_capture_times = {}
        self._cleanup_lock = threading.Lock()
        self._cleanup_cancel_event = threading.Event()
        self._cleanup_thread = None
        if enabled:
            if base_dir is None:
                base_dir = create_screenshot_directory(sys_logger)
            self.base_dir = str(base_dir)
            sys_logger.debug(f'截图功能已启用，保存目录: {base_dir}')
        else:
            self.base_dir = base_dir or 'info_dir/截图'
            sys_logger.debug('截图功能已禁用')

    def start_cleanup(self):
        if not self.enabled:
            return False
        with self._cleanup_lock:
            if self._cleanup_thread is not None and self._cleanup_thread.is_alive():
                return False
            self._cleanup_cancel_event.clear()
            self._cleanup_thread = threading.Thread(
                target=cleanup_old_screenshots,
                kwargs=dict(screenshot_dir=self.base_dir, sys_logger=self.sys_logger,
                            cancel_event=self._cleanup_cancel_event),
                name='screenshot-retention-cleanup', daemon=True)
            self._cleanup_thread.start()
        return True

    def wait_for_cleanup(self, timeout=None):
        with self._cleanup_lock:
            thread = self._cleanup_thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def shutdown(self, timeout=2.0):
        self._cleanup_cancel_event.set()
        return self.wait_for_cleanup(timeout)

    def _record_capture(self, seq):
        key = str(seq) if seq is not None else ''
        with self._capture_lock:
            self._last_capture_times[key] = time.monotonic()

    def capture_fallback(self, page, seq: int = None, action: str = '任务最终失败', recent_seconds: float = 2.0):
        if not self.enabled:
            return None
        key = str(seq) if seq is not None else ''
        with self._capture_lock:
            last_capture = self._last_capture_times.get(key)
        if last_capture is not None and time.monotonic() - last_capture < recent_seconds:
            if self.sys_logger:
                self.sys_logger.debug(f'窗口序号={seq} 近期已有异常截图，跳过兜底截图')
            return None
        try:
            return self.capture(page, seq=seq, action=action)
        except Exception as exc:
            if self.sys_logger:
                self.sys_logger.warning(f'窗口序号={seq} 兜底截图保存失败，已保留原始任务错误')
                self.sys_logger.debug(f'窗口序号={seq} 兜底截图底层异常: {exc}')
            return None

    def capture(self, page, filename: str = None, seq: int = None, action: str = None):
        if not self.enabled:
            return None
        os.makedirs(self.base_dir, exist_ok=True)
        if filename:
            if not filename.endswith('.png'):
                filename = f'{filename}.png'
        else:
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]
            if seq is not None and action:
                filename = f'{timestamp}_窗口序号{seq}_{action}.png'
            elif seq is not None:
                filename = f'{timestamp}_窗口序号{seq}.png'
            elif action:
                filename = f'{timestamp}_{action}.png'
            else:
                filename = f'{timestamp}截图.png'
        try:
            saved_path = page.get_screenshot(path=self.base_dir, name=filename, full_page=False)
            prefix = f'[窗口 {seq}] ' if seq is not None else ''
            detail = f'｜{action}' if action else ''
            self.sys_logger.info(f'{prefix}异常截图已保存{detail}')
            self.sys_logger.debug(f'异常截图完整路径: {saved_path}')
            self._record_capture(seq)
            return saved_path
        except Exception as e:
            fallback_filename = filename if filename else f'fallback_screenshot_{int(time.time())}.png'
            try:
                saved_path = page.get_screenshot(path='.', name=fallback_filename, full_page=False)
                prefix = f'[窗口 {seq}] ' if seq is not None else ''
                detail = f'｜{action}' if action else ''
                self.sys_logger.info(f'{prefix}异常截图已保存{detail}')
                self.sys_logger.debug(f'异常截图使用备用目录保存: {saved_path}')
                self._record_capture(seq)
                return saved_path
            except Exception:
                raise RuntimeError(f'截图保存失败: {e}')

    def disable(self):
        self.enabled = False
        self.sys_logger.debug('📸 截图功能已禁用')

    def enable(self):
        self.enabled = True
        self.sys_logger.debug(f'📸 截图功能已启用，保存目录: {self.base_dir}')

    def is_enabled(self):
        return self.enabled


def create_screenshot_directory(sys_logger=None):
    try:
        if os.name == 'nt':
            if getattr(sys, 'frozen', False):
                base_dir = Path(sys.executable).parent
            else:
                base_dir = Path(__file__).parent.parent.parent
        screenshot_dir = base_dir / 'info_dir' / '截图'
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        return screenshot_dir
    except Exception as e:
        sys_logger.error(f'创建截图目录失败: {str(e)}')
        raise


def init():
    pass
