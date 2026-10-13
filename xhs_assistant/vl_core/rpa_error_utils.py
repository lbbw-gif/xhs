"""Reconstructed error classification and public messages, original lines 20-167."""
import re
from .rpa_error_types import (
    RPA_ERROR_CANCELLED, RPA_ERROR_ELEMENT_NOT_FOUND, RPA_ERROR_LOGIN_REQUIRED,
    RPA_ERROR_PUBLISH_FAILED, RPA_ERROR_TIMEOUT, RPA_ERROR_UNSUPPORTED,
    RPA_ERROR_UNKNOWN, RPA_ERROR_UPLOAD_TIMEOUT, RPA_ERROR_WINDOW, RPA_ERROR_LABELS,
)


class RpaError(RuntimeError):
    def __init__(self, message: str, error_type: str = RPA_ERROR_UNKNOWN):
        super().__init__(message)
        self.error_type = error_type


_RPA_PUBLIC_MESSAGES = {
    RPA_ERROR_CANCELLED: '❌ 任务已取消',
    RPA_ERROR_LOGIN_REQUIRED: '❌ 账号未登录，请重新登录后重试',
    RPA_ERROR_UPLOAD_TIMEOUT: '❌ 素材上传超时，请检查网络后重试',
    RPA_ERROR_PUBLISH_FAILED: '❌ 平台未确认发布成功，请检查页面结果',
    RPA_ERROR_WINDOW: '❌ 浏览器连接已中断，请重新打开窗口',
    RPA_ERROR_TIMEOUT: '❌ 网页操作超时，请稍后重试',
    RPA_ERROR_UNSUPPORTED: '❌ 当前平台暂不支持此操作',
    RPA_ERROR_UNKNOWN: '❌ 网页操作失败，请检查页面状态后重试',
}

# Double backslashes preserved exactly as in the original constants.
# Some patterns may be invalid/ineffective; do not silently fix during recovery.
_RPA_INTERNAL_DETAIL_PATTERNS = (
    r'(?i)drissionpage', r'(?i)chromium(?:element|tab|page|browser|frame|base)',
    r'(?i)(?:elementnotfound|norect|cannotclick|clickfailed|page disconnected|browserconnect|cdp)error',
    r'(?i)traceback\\s*\\(', r'(?i)file\\s+"[^"]+\\.py"',
    r'(?i)\\b(?:xpath|css|selector|locator)\\b',
    r'(?i)\\b(?:run_cdp|websocket|ws://|wss://|remote-debugging-port)\\b',
    r'(?i)<[^>]+\\s+object\\s+at\\s+0x[0-9a-f]+>', r'(?i)\\b0x[0-9a-f]{6,}\\b',
)
_RPA_BUSINESS_MARKERS = ('失败', '未找到', '未检测到', '不可用', '不可操作', '未配置', '未登录',
                         '超时', '取消', '中断', '异常', '页面', '窗口', '上传', '发布', '操作')


def _rpa_public_fallback(error_type: str = '', target_name: str = '网页') -> str:
    if error_type == RPA_ERROR_ELEMENT_NOT_FOUND:
        return f'❌ {target_name}未找到或暂不可操作，请检查页面是否加载完成'
    if error_type == RPA_ERROR_TIMEOUT:
        return f'❌ {target_name}操作超时，请稍后重试'
    if error_type in {'', RPA_ERROR_UNKNOWN}:
        return f'❌ {target_name}操作失败，请检查页面状态后重试'
    if error_type in _RPA_PUBLIC_MESSAGES:
        return _RPA_PUBLIC_MESSAGES[error_type]
    return f'❌ {target_name}操作失败，请检查页面状态后重试'


def sanitize_rpa_public_message(message: str, error_type: str = '', target_name: str = '网页') -> str:
    text = str(message or '').strip()
    fallback = _rpa_public_fallback(error_type, target_name)
    if not text:
        return fallback
    if any(re.search(pattern, text) for pattern in _RPA_INTERNAL_DETAIL_PATTERNS):
        return fallback
    if error_type in {'', RPA_ERROR_UNKNOWN} and not any(marker in text for marker in _RPA_BUSINESS_MARKERS):
        return fallback
    return text


def format_rpa_error_remark(message: str, error_type: str = '') -> str:
    raw_message = str(message or '').strip()
    if not raw_message:
        return ''
    normalized_error_type = str(error_type or '').strip()
    public_message = sanitize_rpa_public_message(raw_message, error_type=normalized_error_type)
    label = RPA_ERROR_LABELS.get(normalized_error_type)
    if not label:
        return public_message
    known_prefixes = tuple(f'{item}：' for item in RPA_ERROR_LABELS.values())
    if public_message.startswith(known_prefixes):
        return public_message
    return f'{label}：{public_message}'


def classify_rpa_error(error: Exception) -> str:
    if isinstance(error, RpaError):
        return error.error_type
    message = str(error)
    message_lower = message.lower()
    rules = [
        (RPA_ERROR_CANCELLED, ['任务被用户取消', '用户取消', '停止信号']),
        (RPA_ERROR_LOGIN_REQUIRED, ['账号未登录', '未登录', 'login']),
        (RPA_ERROR_UPLOAD_TIMEOUT, ['上传超时', '图片上传超时', '视频上传超时']),
        (RPA_ERROR_PUBLISH_FAILED, ['发布失败', '未检测到可见发布成功提示', '发布失败提示']),
        (RPA_ERROR_WINDOW, ['窗口启动失败', '重新打开窗口失败', '浏览器窗口', '获取对应标签页失败']),
        (RPA_ERROR_ELEMENT_NOT_FOUND, ['未找到', '未可见', '定位失败', '操作超时']),
        (RPA_ERROR_UNSUPPORTED, ['尚未实现', '不支持']),
    ]
    for error_type, keywords in rules:
        if any(keyword.lower() in message_lower for keyword in keywords):
            return error_type
    if any(marker in message_lower for marker in
           ('elementnotfounderror', 'norecterror', 'cannotclickerror', 'clickfailederror')):
        return RPA_ERROR_ELEMENT_NOT_FOUND
    if any(marker in message_lower for marker in
           ('pagedisconnectederror', 'browserconnecterror', 'cdperror', 'websocket disconnected')):
        return RPA_ERROR_WINDOW
    if isinstance(error, TimeoutError):
        return RPA_ERROR_TIMEOUT
    return RPA_ERROR_UNKNOWN


def format_rpa_public_error(error: Exception, target_name: str = '目标元素') -> str:
    error_type = classify_rpa_error(error)
    if error_type == RPA_ERROR_TIMEOUT or 'timeout' in str(error).lower():
        return _rpa_public_fallback(RPA_ERROR_TIMEOUT, target_name)
    return _rpa_public_fallback(error_type, target_name)


def format_playwright_error(error: Exception, target_name: str = '目标元素') -> str:
    return format_rpa_public_error(error, target_name)
