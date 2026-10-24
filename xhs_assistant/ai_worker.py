"""One disposable request process: a deadline also covers DNS/TLS initialization.

The child never opens the library or writes job state. Only its owning service
can commit results, after the process has exited.
"""
import multiprocessing
import time
import traceback
from threading import Event, Timer


def describe_error(exc, stage, secret=''):
    from .operation_log import safe_text
    detail = str(exc) if isinstance(exc, ValueError) else ''
    if secret:
        detail = detail.replace(secret, '[已隐藏]')
    frames = traceback.extract_tb(exc.__traceback__)
    location = ('，' + frames[-1].name + ':' + str(frames[-1].lineno)) if frames else ''
    return safe_text(f'{stage}（{type(exc).__name__}{location}）'+('：'+detail if detail else '')+'；未自动重试。')


def _request_child(pipe, config, arguments):
    stage = '接口初始化失败'
    try:
        from .ai_client import ChatClient
        client = ChatClient(config)
        if arguments is None:  # Packaged self-test: initialize only; no request.
            pipe.send(('ok', 'ready'))
        else:
            stage = '接口请求失败'
            pipe.send(('ok', client.rewrite(*arguments)))
    except Exception as exc:
        pipe.send(('error', describe_error(exc, stage, config.get('api_key', ''))))
    finally:
        pipe.close()


class ProcessChatClient:
    def __init__(self, config, *, deadline=None, context=None, target=None):
        self.config = dict(config)
        self.deadline = deadline
        self.context = context or multiprocessing.get_context('spawn')
        self.target = target or _request_child

    def rewrite(self, field, original, rule, product):
        return self._call((field, original, rule, product))

    def probe(self):
        return self._call(None)

    def _call(self, arguments):
        started = time.monotonic()
        limit = started + self.config['timeout']
        if self.deadline is not None:
            limit = min(limit, self.deadline)
        if limit <= started:
            raise ValueError('改写已超过本次总时限；未自动重试。')
        receiver, sender = self.context.Pipe(duplex=False)
        process = self.context.Process(target=self.target, args=(sender, self.config, arguments), daemon=True)
        launched = False
        watchdog = None
        expired = Event()
        def timeout_message():
            return f'改写超时（单字段上限 {self.config["timeout"]} 秒，含接口初始化）；本地请求已停止，服务商是否已受理无法确定；未自动重试。'
        def expire():
            expired.set()
            if process.is_alive():
                process.terminate()
        try:
            process.start()
            launched = True
            sender.close()
            watchdog = Timer(max(0, limit-time.monotonic()), expire)
            watchdog.daemon = True
            watchdog.start()
            while time.monotonic() < limit:
                if receiver.poll(min(.05, max(0, limit-time.monotonic()))):
                    try:
                        kind, value = receiver.recv()
                    except EOFError:
                        if expired.is_set():
                            raise ValueError(timeout_message()) from None
                        raise ValueError('请求进程意外结束，未取得完整结果；未自动重试。') from None
                    if expired.is_set() or time.monotonic() >= limit:
                        break
                    if kind == 'ok':
                        return value
                    raise ValueError(value)
                if not process.is_alive():
                    if expired.is_set():
                        break
                    raise ValueError(f'请求进程意外结束（退出码 {process.exitcode}）；未自动重试。')
            raise ValueError(timeout_message())
        finally:
            if watchdog is not None:
                watchdog.cancel()
                watchdog.join()
            # Do not release the job for a retry while its local child still runs.
            if launched:
                process.join(.2)
                if process.is_alive():
                    process.terminate()
                    process.join(2)
                if process.is_alive():
                    process.kill()
                    process.join()
                process.close()
            receiver.close()
            sender.close()
