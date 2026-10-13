"""Single browser entry point. Missing evidence must never trigger fallback."""
from .readiness import require_ready


def bind_window(sequence, *, fill_test_scope=None):
    from .runtime import resolve_window
    return resolve_window(sequence,fill_test_scope=fill_test_scope)


def execute(job, stop, notify, identity, *, fill_only=False, logger=None,
            folder=None, fill_test_scope=None, capture_failures=True):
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
        capture_failures=capture_failures)
    try:
        return core.run(job,stop,notify,identity,fill_only=fill_only)
    finally:
        close()


def execute_offline(core, job, stop, notify, identity, *, fill_only=False):
    """Explicit injected test route; never selects or constructs real drivers."""
    if core.simulated is not True:
        raise ValueError('离线执行入口只接受明确标记的模拟核心')
    return core.run(job, stop, notify, identity, fill_only=fill_only)
