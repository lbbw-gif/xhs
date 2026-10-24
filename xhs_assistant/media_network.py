"""Disposable network processes with cancellation and an initialization-inclusive deadline."""
import multiprocessing
import os
import time
from threading import Event, Timer


class MediaServiceError(ValueError):
    def __init__(self, message, kind='file', retry_after=0):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


def _network_child(pipe, operation, arguments):
    try:
        if operation == 'probe':
            import requests
            with requests.Session():
                import ssl
                ssl.create_default_context()
            value = 'ready'
        else:
            if os.environ.get('XHS_OFFLINE_SERVICES') == '1':
                raise MediaServiceError('离线模式禁止外部服务请求。', 'offline')
            if operation == 'provenance':
                from .provenance import check_file
                value = check_file(**arguments)
            elif operation == 'updates':
                from .component_updates import fetch_updates
                value = fetch_updates(**arguments)
            else:
                raise MediaServiceError('未知外部服务操作。')
        pipe.send(('ok', value))
    except Exception as exc:
        if isinstance(exc, MediaServiceError):
            error = (str(exc), exc.kind, exc.retry_after)
        else:
            error = ('外部服务未完成（'+type(exc).__name__+'）；未自动重试。', 'network', 0)
        pipe.send(('error', error))
    finally:
        pipe.close()


def run_network(operation, arguments, timeout, cancel=None, *, target=None):
    """The child never opens a database; returning also guarantees it has exited."""
    cancel = cancel or Event()
    if cancel.is_set():
        raise MediaServiceError('检测已停止；未自动重试。', 'cancelled')
    context = multiprocessing.get_context('spawn')
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=target or _network_child, args=(sender, operation, arguments), daemon=True)
    expired = Event()
    started = time.monotonic()
    watchdog = None
    launched = False
    def expire():
        expired.set()
        if process.is_alive():
            process.terminate()
    try:
        process.start()
        launched = True
        sender.close()
        watchdog = Timer(max(0, timeout-(time.monotonic()-started)), expire)
        watchdog.daemon = True
        watchdog.start()
        while not expired.is_set() and time.monotonic()-started < timeout:
            if cancel.is_set():
                raise MediaServiceError('请求已停止；服务方是否已受理无法确定，未自动重试。', 'cancelled')
            if receiver.poll(.05):
                try:
                    kind, value = receiver.recv()
                except EOFError:
                    break
                if expired.is_set() or time.monotonic()-started >= timeout:
                    break
                if kind == 'ok':
                    return value
                raise MediaServiceError(*value)
            if not process.is_alive():
                raise MediaServiceError('请求进程意外结束；未自动重试。', 'network')
        raise MediaServiceError(f'请求超时（总上限 {timeout} 秒，含初始化）；本地请求已停止，未自动重试。', 'timeout')
    finally:
        if watchdog:
            watchdog.cancel()
            watchdog.join()
        if launched:
            process.join(.1)
            if process.is_alive():
                process.terminate()
                process.join(2)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()
        receiver.close()
        sender.close()


def response_json(response):
    """Bound both successful and error bodies; never include raw server bodies in errors."""
    import json
    data = bytearray()
    for block in response.iter_content(65536):
        data.extend(block)
        if len(data) > 1_000_000:
            raise MediaServiceError('返回内容过大，未采用。', 'response')
    try:
        return json.loads(data)
    except (ValueError, UnicodeError):
        raise MediaServiceError('返回内容无法解析；未取得完整结果。', 'response') from None
