"""Production dependencies for explicitly selected publication tasks.

No code here is called by startup. Layout is explicit host input, not inferred
from an account or copied from the original concurrent task scheduler.
Each runtime owns its CDP connections and releases them without closing user
tabs or windows; incomplete release retains an address lease to prevent reuse.
"""
from .readiness import require_ready


def _local_transport(fill_test_scope):
    import requests
    session=requests.Session()
    session.trust_env=False
    def post(path,payload):
        if path not in ('/browser/list','/browser/open','/browser/pids'):
            raise ValueError('不支持的比特操作')
        if fill_test_scope is not None and path!='/browser/list':
            selected=payload.get('id') if path=='/browser/open' else payload.get('ids')
            expected=fill_test_scope.profile_id if path=='/browser/open' else [fill_test_scope.profile_id]
            if selected!=expected:raise ValueError('请求超出获准窗口')
        response=session.post('http://127.0.0.1:54345'+path,json=payload,
                              timeout=(5,30),allow_redirects=False)
        response.raise_for_status()
        return response.json()
    return post,session.close


def prepare_fill_scope(sequence, snapshot_id, *, explicitly_approved=False):
    """Resolve only the user-selected number for a newly approved fill test.

    No page connection, account inspection, or persisted authorization.
    """
    if (explicitly_approved is not True or type(sequence) is not int or sequence <= 0
            or not isinstance(snapshot_id, str) or not snapshot_id.strip()):
        raise ValueError('必须明确授权窗口和成稿的仅填写测试')
    import time
    import random
    from .bit_api import BitAPI
    from ..publication_contracts import FillTestScope
    post, close = _local_transport(None)
    try:
        profile = BitAPI(post=post, sleep=time.sleep, randint=random.randint).lookup(sequence)
        return FillTestScope(sequence, profile, snapshot_id)
    finally:
        close()


def resolve_window(sequence, *, fill_test_scope=None):
    if type(sequence) is not int or sequence <= 0:
        raise ValueError('无效窗口编号')
    if fill_test_scope is None:
        require_ready()
    else:
        from ..publication_contracts import FillTestScope
        if (not isinstance(fill_test_scope,FillTestScope) or
                type(sequence) is not int or sequence!=fill_test_scope.sequence or
                not fill_test_scope.profile_id or not fill_test_scope.snapshot_id):
            raise ValueError('窗口不在获准填写范围内')
    import time
    import random
    from .bit_api import BitAPI
    post,close=_local_transport(fill_test_scope)
    try:
        profile=BitAPI(post=post,sleep=time.sleep,randint=random.randint).lookup(sequence)
        if fill_test_scope is not None and profile!=fill_test_scope.profile_id:
            raise ValueError('窗口编号对应的环境 ID 已变化')
        return {'base_url':'http://127.0.0.1:54345','sequence':sequence,
                'profile_id':profile,'identity_mode':'window'}
    finally:
        close()


def create_runtime(*, geometry=None, size=None, location=None, folder, warning,
                   fill_test_scope=None, job=None, fill_only=False, capture_failures=True, window_layouts=None):
    # Must precede Session creation, browser imports and OS/browser operations.
    if fill_test_scope is None:
        require_ready()
        from ..publication_contracts import PublishJob
        if (not isinstance(job, PublishJob) or type(job.sequence) is not int
                or job.sequence <= 0 or not job.profile_id or not job.snapshot_id):
            raise ValueError('必须提供明确窗口和冻结任务')
    else:
        from ..publication_contracts import FillTestScope
        if not isinstance(fill_test_scope,FillTestScope):
            raise ValueError('无效填写测试范围')
        fill_test_scope.validate(job,fill_only)
    arrange_window = True
    if window_layouts is not None:
        from .desktop_layout import WindowLayoutPlan
        if not isinstance(window_layouts, WindowLayoutPlan) or job.sequence not in window_layouts.sequences:
            raise ValueError('窗口不属于本批排列范围')
        arrange_window = window_layouts.mode == 'tile'
        layout = window_layouts.get(job.sequence)
        if layout is not None:
            geometry, size, location = layout.geometry, layout.size, layout.location
    import random
    import time
    import numpy as np
    from DrissionPage import WebPage
    from .existing_instance import existing_options
    from DrissionPage._functions.keys import Keys
    from .manual_actions import ManualActions
    from .assembly import assemble
    from .diagnostics import FailureDiagnostics
    from .resources import RuntimeResources
    from .foreground import ForegroundController
    if geometry is None and arrange_window:
        from .desktop_layout import measure_layout
        layout=measure_layout()
        geometry,size,location=layout.geometry,layout.size,layout.location

    post,close=_local_transport(fill_test_scope)
    resources=RuntimeResources(WebPage, close)
    try:
        core = assemble(post=post, options_factory=existing_options,
            page_factory=resources.construct_page, actions_factory=ManualActions, keys=Keys,
            geometry=geometry, size=size, location=location, arrange_window=arrange_window,
            foreground=ForegroundController(),
            sleep=time.sleep, randint=random.randint, uniform=np.random.uniform,
            choice=np.random.choice, warning=warning, simulated=False,
            diagnostics=FailureDiagnostics(folder) if capture_failures else None)
        def cleanup():
            return resources.close()
        cleanup.finish_window = resources.finish_window
        return core,cleanup
    except BaseException:
        resources.close()
        raise
