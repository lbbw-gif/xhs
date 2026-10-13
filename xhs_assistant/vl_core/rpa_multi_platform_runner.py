"""Original sequential platform runner; publisher implementations are separate."""
from .rpa_error_types import RPA_ERROR_CANCELLED, RPA_ERROR_UNSUPPORTED, RPA_ERROR_UNKNOWN, RPA_ERROR_WINDOW
from .rpa_error_utils import RpaError, classify_rpa_error, format_rpa_public_error
from .rpa_platform_registry import (PLATFORM_NAMES, apply_aggregate_platform_status,
    ensure_platforms_authorized, get_platform_publisher_class, get_platform_publish_url,
    get_task_platforms, platform_remark_column, platform_status_column)
from .rpa_status_types import (RPA_STATUS_CANCELLED, RPA_STATUS_ERROR, RPA_STATUS_PUBLISHED,
    RPA_STATUS_PUBLISHING, RPA_STATUS_UNSUPPORTED)

FATAL_PLATFORM_ERROR_TYPES = {RPA_ERROR_CANCELLED, RPA_ERROR_WINDOW}


def _normalized_page_url(url):
    return str(url or '').split('#', 1)[0].split('?', 1)[0].rstrip('/')


def _task_log_prefix(task_number, task_total, seq):
    if task_number is not None and task_total is not None:
        return f'[任务 {task_number}/{task_total}｜窗口 {seq}]'
    return f'[窗口 {seq}]'


def _navigate_to_platform_publish_page(page, platform_id, seq, sys_logger, log_prefix):
    target_url = get_platform_publish_url(platform_id)
    current_url = str(getattr(page, 'url', '') or '')
    if _normalized_page_url(current_url) == _normalized_page_url(target_url):
        sys_logger.debug(f'窗口序号={seq} 已位于{PLATFORM_NAMES[platform_id]}发布页面，复用当前页面: {current_url}')
        return target_url
    sys_logger.info(f'{log_prefix} 打开发布页面：开始｜{PLATFORM_NAMES[platform_id]}')
    result = page.get(target_url, retry=3, interval=3, timeout=15)
    if result is False:
        raise RuntimeError(f'窗口序号={seq} {PLATFORM_NAMES[platform_id]}发布页面打开失败: {target_url}')
    sys_logger.info(f'{log_prefix} 打开发布页面：完成｜{PLATFORM_NAMES[platform_id]}')
    return target_url


def _notify_platform_callback(platform_callback, task_config, platform_id, status, error_msg='', error_type=''):
    if platform_callback:
        platform_callback(task_config, platform_id, status, error_msg, error_type)


def execute_multi_platform_publish(page, seq, task_config, typing_speed, screenshot_mgr, sys_logger,
    stop_check=None, platform_callback=None, preopened_publish_url='', allowed_platforms=None,
    task_number=None, task_total=None, rpa_timeout_config=None):
    platform_ids = get_task_platforms(task_config)
    if not platform_ids:
        raise RuntimeError(f'窗口序号={seq} 任务未配置发布平台')
    if allowed_platforms is not None:
        ensure_platforms_authorized(platform_ids, allowed_platforms)
    executed_count = 0
    last_error = last_error_type = ''
    log_prefix = _task_log_prefix(task_number, task_total, seq)
    for platform_id in platform_ids:
        if allowed_platforms is not None:
            ensure_platforms_authorized([platform_id], allowed_platforms)
        if stop_check and stop_check():
            error_msg = f'窗口序号={seq} 任务被用户取消'
            task_config['当前平台'] = PLATFORM_NAMES[platform_id]
            task_config[platform_status_column(platform_id)] = RPA_STATUS_CANCELLED
            task_config[platform_remark_column(platform_id)] = error_msg
            task_config['_error_type'] = RPA_ERROR_CANCELLED
            apply_aggregate_platform_status(task_config)
            _notify_platform_callback(platform_callback, task_config, platform_id, '错误', error_msg, RPA_ERROR_CANCELLED)
            task_config['当前平台'] = ''
            apply_aggregate_platform_status(task_config)
            raise RpaError(error_msg, error_type=RPA_ERROR_CANCELLED)
        status_col, remark_col = platform_status_column(platform_id), platform_remark_column(platform_id)
        if str(task_config.get(status_col, '') or '').strip() == RPA_STATUS_PUBLISHED:
            sys_logger.info(f'{log_prefix} {PLATFORM_NAMES[platform_id]}：跳过｜状态已发布')
            continue
        task_config['当前平台'] = PLATFORM_NAMES[platform_id]
        task_config[status_col] = RPA_STATUS_PUBLISHING
        task_config[remark_col] = ''
        apply_aggregate_platform_status(task_config)
        _notify_platform_callback(platform_callback, task_config, platform_id, '开始')
        try:
            target_url = get_platform_publish_url(platform_id)
            if _normalized_page_url(target_url) == _normalized_page_url(preopened_publish_url):
                preopened_publish_url = ''
            else:
                _navigate_to_platform_publish_page(page=page, platform_id=platform_id, seq=seq,
                                                   sys_logger=sys_logger, log_prefix=log_prefix)
            publisher_class = get_platform_publisher_class(platform_id)
            publisher = publisher_class(page=page, seq=seq, task_config=task_config, typing_speed=typing_speed,
                screenshot_mgr=screenshot_mgr, sys_logger=sys_logger, stop_check=stop_check,
                task_number=task_number, task_total=task_total, rpa_timeout_config=rpa_timeout_config)
            if task_config.get('_fill_only'):
                publisher.exec_fill_only()
            else:
                publisher.exec_push()
            task_config[status_col] = RPA_STATUS_PUBLISHED
            task_config[remark_col] = ''
            executed_count += 1
            apply_aggregate_platform_status(task_config)
            _notify_platform_callback(platform_callback, task_config, platform_id, '完成')
        except Exception as error:
            error_type = classify_rpa_error(error)
            sys_logger.debug(f'窗口序号={seq} {PLATFORM_NAMES[platform_id]}发布原始异常: {error}')
            if screenshot_mgr and error_type not in {RPA_ERROR_CANCELLED, RPA_ERROR_UNSUPPORTED}:
                screenshot_mgr.capture_fallback(page, seq=seq, action=f'{PLATFORM_NAMES[platform_id]}任务最终失败')
            error_msg = format_rpa_public_error(error, f'{PLATFORM_NAMES[platform_id]}发布')
            platform_status = (RPA_STATUS_CANCELLED if error_type == RPA_ERROR_CANCELLED else
                               RPA_STATUS_UNSUPPORTED if error_type == RPA_ERROR_UNSUPPORTED else RPA_STATUS_ERROR)
            task_config[status_col] = platform_status
            task_config[remark_col] = error_msg
            task_config['_error_type'] = error_type or RPA_ERROR_UNKNOWN
            last_error, last_error_type = error_msg, error_type or RPA_ERROR_UNKNOWN
            apply_aggregate_platform_status(task_config)
            _notify_platform_callback(platform_callback, task_config, platform_id, '错误', error_msg, last_error_type)
            if error_type in FATAL_PLATFORM_ERROR_TYPES:
                task_config['当前平台'] = ''
                apply_aggregate_platform_status(task_config)
                raise
            sys_logger.warning(f'{log_prefix} {PLATFORM_NAMES[platform_id]}发布失败，继续下一平台｜{error_msg}')
    task_config['当前平台'] = ''
    overall_status, overall_remark = apply_aggregate_platform_status(task_config)
    success = overall_status == RPA_STATUS_PUBLISHED
    if success:
        task_config.pop('_error_type', None)
    return dict(status='success' if success else 'failed', task_status=overall_status,
        task_remark=overall_remark, error='' if success else overall_remark or last_error or '存在平台未发布成功',
        error_type='' if success else last_error_type or RPA_ERROR_UNKNOWN, executed_platform_count=executed_count)
