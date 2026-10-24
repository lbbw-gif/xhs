"""Single browser entry point. Missing evidence must never trigger fallback."""
from .readiness import require_ready


def bind_window(sequence, *, fill_test_scope=None):
    from .runtime import resolve_window
    return resolve_window(sequence,fill_test_scope=fill_test_scope)


def execute(job, stop, notify, identity, *, fill_only=False, logger=None,
            folder=None, fill_test_scope=None, capture_failures=True, window_action='keep', window_layouts=None):
    if window_action not in ('keep', 'minimize'):
        raise ValueError('无效发布后窗口操作')
    if fill_test_scope is None:
        require_ready()
    else:
        from ..publication_contracts import FillTestScope
        if not isinstance(fill_test_scope,FillTestScope):raise ValueError('无效填写测试范围')
        fill_test_scope.validate(job,fill_only)
    if stop.is_set():return {'status':'cancelled','attempted':False}
    if folder is None:raise ValueError('必须提供独立执行日志目录')
    from .runtime import create_runtime
    core,close=create_runtime(folder=folder,warning=lambda message: logger.warning(message) if logger else None,
        fill_test_scope=fill_test_scope,job=job,fill_only=fill_only,
        capture_failures=capture_failures, window_layouts=window_layouts)
    result = None
    try:
        result = core.run(job,stop,notify,identity,fill_only=fill_only)
        return result
    finally:
        warnings = []
        if (not fill_only and isinstance(result, dict) and result.get('status') == 'success'
                and result.get('success_page') and window_action == 'minimize'):
            try:
                close.finish_window(window_action)
            except Exception:
                warnings.append('window_finish_failed')
        try:
            warnings.extend(close() or [])
        except Exception:
            warnings.append('runtime_cleanup_failed')
        if warnings:
            if isinstance(result, dict):
                result['cleanup_warnings'] = warnings
            if logger:
                try:
                    logger.warning('浏览器连接释放未完整完成：%s', ', '.join(warnings))
                except Exception:
                    pass


def execute_offline(core, job, stop, notify, identity, *, fill_only=False):
    """Explicit injected test route; never selects or constructs real drivers."""
    if core.simulated is not True:
        raise ValueError('离线执行入口只接受明确标记的模拟核心')
    return core.run(job, stop, notify, identity, fill_only=fill_only)
