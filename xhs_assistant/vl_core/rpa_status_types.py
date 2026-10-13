"""Original task/callback states, reconstructed from lines 7-71."""
from .rpa_error_types import RPA_ERROR_CANCELLED

RPA_STATUS_UNPUBLISHED = '未发布'
RPA_STATUS_PENDING_PUBLISH = '待发布'
RPA_STATUS_PUBLISHING = '发布中'
RPA_STATUS_PUBLISHED = '已发布'
RPA_STATUS_PARTIAL = '部分成功'
RPA_STATUS_CANCELLED = '已取消'
RPA_STATUS_EXPIRED = '已过期'
RPA_STATUS_ERROR = '错误!'
RPA_STATUS_EXCEPTION = '异常!'
RPA_STATUS_UNSUPPORTED = '不支持'
RPA_CALLBACK_PENDING = '待发布'
RPA_CALLBACK_START = '开始'
RPA_CALLBACK_DONE = '完成'
RPA_CALLBACK_ERROR = '错误'
RPA_CALLBACK_EXPIRED = RPA_STATUS_EXPIRED
RPA_FAILED_STATUSES = (RPA_STATUS_ERROR, RPA_STATUS_EXCEPTION, RPA_STATUS_UNSUPPORTED,
                       RPA_STATUS_CANCELLED, RPA_STATUS_PARTIAL)
RPA_EXPIRED_FILTER_STATUSES = (RPA_STATUS_EXPIRED, RPA_STATUS_ERROR, RPA_STATUS_EXCEPTION,
                               RPA_STATUS_UNSUPPORTED, RPA_STATUS_CANCELLED)
RPA_REEXECUTE_BLOCKED_STATUSES = (RPA_STATUS_PUBLISHED, RPA_STATUS_EXPIRED,
                                 RPA_STATUS_EXCEPTION, RPA_STATUS_UNSUPPORTED)


def status_for_error_type(error_type: str = '') -> str:
    return RPA_STATUS_CANCELLED if error_type == RPA_ERROR_CANCELLED else RPA_STATUS_ERROR


def callback_status_to_task_status(callback_status: str, error_type: str = '') -> str:
    if callback_status == RPA_CALLBACK_PENDING:
        return RPA_STATUS_PENDING_PUBLISH
    if callback_status == RPA_CALLBACK_START:
        return RPA_STATUS_PUBLISHING
    if callback_status == RPA_CALLBACK_DONE:
        return RPA_STATUS_PUBLISHED
    if callback_status == RPA_CALLBACK_ERROR:
        return status_for_error_type(error_type)
    if callback_status == RPA_CALLBACK_EXPIRED:
        return RPA_STATUS_EXPIRED
    return callback_status


def join_statuses(statuses) -> str:
    return ', '.join(statuses)
