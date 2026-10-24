"""Single-article lifecycle shared by injected offline runs and future runtime.

No scheduler, no task sleep, no whole-note retry, and no secondary webpage judge.
"""
from threading import Lock

from .readiness import EvidenceMissing
from .foreground import WindowForegroundError


class Stopped(Exception):
    pass


class PublishPipeline:
    def __init__(self, lifecycle, actions_factory, products_factory, *, simulated,
                 check_alive=None, diagnostics=None):
        self.lifecycle = lifecycle
        self.actions_factory = actions_factory
        self.products_factory = products_factory
        self.simulated = simulated
        self.check_alive, self.diagnostics = check_alive, diagnostics
        self._lock = Lock()
        self._executions = set()

    def run(self, job, stop, notify, identity, *, fill_only=False):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError('操盘手核心正在执行另一篇任务')
        try:
            if identity in self._executions:
                raise RuntimeError('执行 ID 已使用，禁止再次执行')
            self._executions.add(identity)
            return self._run(job, stop, notify, fill_only=fill_only)
        finally:
            self._lock.release()

    def _run(self, job, stop, notify, *, fill_only):
        attempted = False
        success = False
        stage = 'window'
        tab = None
        screenshots = []
        diagnostic_error = None
        def boundary():
            if not attempted and stop.is_set():
                raise Stopped()
            if not attempted and tab is not None and hasattr(self.lifecycle,'ensure_visible'):
                self.lifecycle.ensure_visible()
        def phase(name):
            nonlocal stage
            boundary()
            stage = name
            notify(name)
        def result(status, **kwargs):
            return dict(status=status, simulated=self.simulated, stage=stage,
                        screenshots=list(screenshots), diagnostic_error=diagnostic_error,
                        attempted=attempted, success_page=success,
                        success_evidence=({'source': 'publish_note@4632-4688',
                            'selector': 'xpath://*[text()="发布成功"]',
                            'method': 'wait.ele_displayed', 'timeout': 60,
                            'simulated': self.simulated} if success else None), **kwargs)
        try:
            boundary()
            # Fail invalid binding before any injected connection/action calls.
            if job.bind_product and (not isinstance(job.product_id, str) or not job.product_id.strip()):
                raise ValueError('绑定商品需要有效商品 ID')
            phase('window')
            tab = self.lifecycle.acquire(job)
            # Host safety adaptation: original false branch constructs but does
            # not raise RuntimeError. Refuse actions on a reported closed window.
            if self.check_alive is not None and not self.check_alive(job.profile_id):
                raise RuntimeError('浏览器已被关闭')
            tab.browser_name = f'浏览器[{job.sequence}]'
            tab.seq = job.sequence
            actions = self.actions_factory(tab, boundary)
            phase('prepare')
            actions.prepare()
            phase('upload')
            actions.upload(job.images)
            if job.title:
                phase('title')
                actions.title(job.title)
                actions.check_lengths()
            if job.body:
                phase('description')
                actions.description(job.body)
                actions.check_lengths()
            # Empty-topic/product source branches skip their field functions.
            if job.topics:
                phase('topics')
                actions.topics(job.topics)
                actions.check_lengths()
            actions.fields_finished()
            if job.bind_product:
                phase('product')
                self.products_factory(actions).add(job.product_id)
            phase('ready_to_submit')
            target = actions.submit_target()
            if fill_only:
                return result('success', filled=True)
            # Source moved + clicked in one expression. Split is the documented
            # host adaptation so durable submit intent precedes the click only.
            mover = actions.move_to_submit(target)
            boundary()
            stage = 'submit_intent'
            notify('submit_intent')  # synchronous; exception means ZERO clicks
            attempted = True
            stage = 'submit'
            # No fallback target.click(): a failure may follow a delivered click.
            mover.click(target)
            stage = 'wait_success'
            if actions.wait_success() == False:
                raise TimeoutError('发布结果待核实')
            success = True
            stage = 'success_page'
            notify('success_page')
            stage = 'cleanup'
            actions.finish()
            return result('success')
        except Stopped:
            return result('cancelled', error_type='cancelled')
        except Exception as exc:
            if tab is not None and self.diagnostics is not None:
                try:
                    screenshots.append(self.diagnostics.capture(tab, stage))
                except Exception as diagnostic_exc:
                    diagnostic_error = type(diagnostic_exc).__name__
            if success:
                try:
                    notify('post_publish_warning')
                except Exception:
                    pass  # local success flag still survives callback failure
            category = ('post_publish' if success else 'uncertain' if attempted else
                        'window_error' if isinstance(exc,WindowForegroundError) else
                        'evidence_missing' if isinstance(exc, EvidenceMissing) else 'unknown')
            # Don't copy raw transport/DOM exception text into business logs.
            return result('failed', error_type=category, exception_class=type(exc).__name__,
                          error='发布成功后的处理失败' if success else
                                '发布结果待核实' if attempted else
                                '指定窗口未能恢复到前台，请手动打开该窗口后重新开始。' if isinstance(exc,WindowForegroundError) else
                                '提交前执行未完成')
