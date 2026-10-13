"""Original error constants, reconstructed from module bytecode."""
RPA_ERROR_CANCELLED = 'cancelled'
RPA_ERROR_LOGIN_REQUIRED = 'login_required'
RPA_ERROR_UPLOAD_TIMEOUT = 'upload_timeout'
RPA_ERROR_PUBLISH_FAILED = 'publish_failed'
RPA_ERROR_WINDOW = 'window_error'
RPA_ERROR_ELEMENT_NOT_FOUND = 'element_not_found'
RPA_ERROR_TIMEOUT = 'timeout'
RPA_ERROR_UNSUPPORTED = 'unsupported'
RPA_ERROR_UNKNOWN = 'unknown'

RPA_ERROR_LABELS = {
    RPA_ERROR_CANCELLED: '用户取消', RPA_ERROR_LOGIN_REQUIRED: '账号未登录',
    RPA_ERROR_UPLOAD_TIMEOUT: '上传超时', RPA_ERROR_PUBLISH_FAILED: '发布失败',
    RPA_ERROR_WINDOW: '窗口异常', RPA_ERROR_ELEMENT_NOT_FOUND: '页面元素未找到',
    RPA_ERROR_TIMEOUT: '操作超时', RPA_ERROR_UNSUPPORTED: '功能尚未实现',
    RPA_ERROR_UNKNOWN: '未知错误',
}
