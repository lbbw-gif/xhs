"""Serial JSONL engine session with idle release and a request-boundary stop."""
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from .cleaner import run_batch
from .process_job import ProcessJob
from ..storage import write_json


def resolve_engine(executable):
    script = Path(executable).parent / '_internal/engine_scripts/ctrlregen_batch.py'
    if not script.is_file(): return None
    local = Path.home() / 'AppData/Local'
    roots = [Path(os.environ.get('LOCALAPPDATA', local)) / 'ImageMarkCleaner', local / 'ImageMarkCleaner']
    roots.extend(p/'LocalCache/Local/ImageMarkCleaner' for p in sorted((local/'Packages').glob('OpenAI.Codex_*')))
    for root in dict.fromkeys(roots):
        try: cfg = json.loads((root/'engine-config.json').read_text(encoding='utf-8'))['ctrlregen']
        except (OSError, ValueError, KeyError, TypeError): cfg = {}
        directory = Path(cfg.get('directory') or root/'engines/ctrlregen')
        python = Path(cfg.get('python') or directory/'.venv/Scripts/python.exe')
        if not (directory/'src').is_dir() or not python.is_file():
            directory = root/'engines/ctrlregen'; python = directory/'.venv/Scripts/python.exe'
        if (directory/'src').is_dir() and python.is_file():
            # File identities invalidate the session after engine/script replacement.
            paths = [Path(executable), script, python, directory/'src/ctrlregen/engine.py']
            identity = tuple((str(p.resolve()), p.stat().st_mtime_ns, p.stat().st_size) for p in paths)
            return (str(python), str(script), str(directory), cfg.get('device') or 'cuda', identity)
    return None


class EngineSession:
    def __init__(self, idle_seconds=300, resolver=resolve_engine):
        self.idle_seconds = idle_seconds; self.resolver = resolver
        self.lock = threading.RLock(); self.stop = threading.Event()
        self.mode = '会话模式'
        self.process = None; self.key = None; self.timer = None; self.generation = 0
        self.job = None; self.errors = None; self.reader = None; self.lines = None

    def prepare(self):
        self.stop.clear()

    def request_stop(self):
        self.stop.set()

    def _close(self):
        self.generation += 1
        if self.timer: self.timer.cancel(); self.timer = None
        process = self.process; self.process = None; self.key = None
        if process:
            if process.poll() is None:
                try:
                    process.stdin.write('{"protocol":1,"op":"shutdown"}\n'); process.stdin.flush()
                    process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    if self.job: self.job.close()
                    if not self.job and process.poll() is None and os.name == 'nt':
                        try:
                            subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,
                                           creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),timeout=5)
                        except (OSError, subprocess.TimeoutExpired): pass
                    if process.poll() is None: process.kill()
                    process.wait(timeout=10)
            if self.job: self.job.close()
            if self.reader: self.reader.join(timeout=2)
            for stream in (process.stdin, process.stdout):
                try: stream.close()
                except OSError: pass
        if self.job: self.job.close(); self.job = None
        if self.errors: self.errors.close(); self.errors = None

    def close(self):
        with self.lock: self._close()

    def _start(self, key, directory):
        if self.process and self.key == key and self.process.poll() is None: return
        self._close()
        python, script, engine, device, _ = key
        env = os.environ.copy(); env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
        self.errors = (directory/'engine-stderr.txt').open('w',encoding='utf-8')
        try:
            self.process = subprocess.Popen([python,script,'--upstream-dir',engine,'--device',device],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.errors,text=True,encoding='utf-8',
                errors='replace',bufsize=1,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.job = ProcessJob(self.process)
        except Exception:
            if self.process:
                self.process.kill(); self.process.wait(); self.process = None
            self.errors.close(); self.errors = None; raise
        self.key = key; self.lines = queue.Queue()
        process = self.process; lines = self.lines
        def read():
            try:
                for line in process.stdout: lines.put(line)
            finally: lines.put(None)
        self.reader = threading.Thread(target=read,daemon=True); self.reader.start()

    def _one(self, request, event, log, timeout):
        key = request['task_id']; output = Path(request['output_dir'])/'processed.png'
        message = {'protocol':1,'op':'process','request_id':key,'input':request['input_path'],
                   'output':str(output),**request['parameters']}
        event({'event':'stage','task_id':key,'message':'CtrlRegen 处理中（连续会话）'})
        self.process.stdin.write(json.dumps(message,ensure_ascii=False)+'\n'); self.process.stdin.flush()
        deadline = time.monotonic()+timeout
        while True:
            remaining = deadline-time.monotonic()
            if remaining <= 0: raise TimeoutError('引擎处理超时，未自动重试')
            try: line = self.lines.get(timeout=min(.25,remaining))
            except queue.Empty:
                if self.process.poll() is not None: raise RuntimeError('引擎异常退出，未自动重试')
                continue
            if line is None: raise RuntimeError('引擎未返回完整结果，未自动重试')
            log.write(line); log.flush()
            try: result = json.loads(line)
            except ValueError: continue
            if not isinstance(result,dict): continue
            if result.get('event') not in ('progress','result'): continue
            if result.get('protocol') != 1 or result.get('request_id') != key:
                raise ValueError('引擎返回协议或图片标识不匹配')
            if result['event'] == 'progress':
                event({'event':'stage','task_id':key,'message':result.get('message','处理中')}); continue
            if result.get('ok') is not True: raise RuntimeError(result.get('error') or '引擎处理失败，未自动重试')
            payload = result.get('payload') or {}
            if Path(payload.get('output','')).resolve() != output.resolve(): raise ValueError('引擎返回输出路径不匹配')
            event({'event':'complete','task_id':key,'result':{'task_id':key,'task_status':'succeeded',
                   'mode':'ctrlregen','output_path':str(output),'warnings':[],'pixel_processing':payload}})
            return

    def __call__(self, executable, requests, directory, on_event, timeout=3600):
        with self.lock:
            self.generation += 1
            if self.timer: self.timer.cancel(); self.timer = None
            directory = Path(directory)
            try:
                directory.mkdir(parents=True,exist_ok=False)
                write_json(directory/'request.json',{'requests':requests})
                key = self.resolver(executable)
                self.mode = '会话模式' if key else '兼容模式（逐张加载，不保温）'
                if not key: self._close()
                with (directory/'events.jsonl').open('w',encoding='utf-8') as log:
                    for request in requests:
                        if self.stop.is_set():
                            on_event({'event':'cancelled','task_id':request['task_id']}); continue
                        if request['mode'] != 'ctrlregen' or request.get('score_synthid') is not False:
                            raise ValueError('仅支持不评分的 CtrlRegen')
                        if key:
                            self._start(key,directory)
                            self._one(request,on_event,log,max(1,timeout/max(1,len(requests))))
                        else:
                            on_event({'event':'stage','task_id':request['task_id'],'message':'兼容模式：逐张加载；当前安装不支持模型保温'})
                            run_batch(executable,[request],directory/('compat-'+request['task_id']),on_event,
                                      timeout=max(1,timeout/max(1,len(requests))))
            except Exception:
                self._close(); raise
            finally:
                if self.process:
                    self.generation += 1; generation = self.generation
                    def expire():
                        with self.lock:
                            if generation == self.generation: self._close()
                    self.timer = threading.Timer(self.idle_seconds,expire); self.timer.daemon = True; self.timer.start()
