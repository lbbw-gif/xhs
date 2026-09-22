"""Adapt the existing legacy worker protocol. Never infer success from exit code alone."""
from __future__ import annotations
import json
import os
import subprocess
import threading
from pathlib import Path
from ..storage import write_json


def run_batch(executable, requests, directory, on_event, timeout=3600):
    """One serial engine session; report events as they arrive, with scoring disabled."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    for request in requests:
        if request['mode'] != 'ctrlregen' or request.get('score_synthid') is not False:
            raise ValueError('仅支持关闭评分的 CtrlRegen 请求')
    request_path = directory / 'request.json'
    write_json(request_path, {'requests': requests})
    env = os.environ.copy()
    env['LOCALAPPDATA'] = str(directory / 'worker-config')
    # Existing model caches are reused; never initiate an implicit model download.
    env['HF_HUB_OFFLINE'] = '1'
    env['TRANSFORMERS_OFFLINE'] = '1'
    timed_out = threading.Event()
    with (directory / 'stderr.txt').open('w', encoding='utf-8') as errors, (directory / 'events.jsonl').open('w', encoding='utf-8') as log:
        process = subprocess.Popen([str(executable), '--worker', '--batch-request', str(request_path)],
            stdout=subprocess.PIPE, stderr=errors, text=True, encoding='utf-8', errors='replace', env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        def terminate():
            timed_out.set()
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            else: process.kill()
        timer = threading.Timer(timeout, terminate); timer.daemon = True; timer.start()
        seen = set(); expected = {r['task_id'] for r in requests}
        try:
            for line in process.stdout:
                log.write(line); log.flush()
                try: event = json.loads(line)
                except json.JSONDecodeError: continue
                if not isinstance(event, dict): continue
                if event.get('event') == 'complete':
                    key = event.get('task_id')
                    if key in seen: raise ValueError('图片 worker 返回重复任务')
                    completed_results(line, {key} if key in expected else expected)
                    seen.add(key)
                    on_event(event)
                elif event.get('event') == 'stage' and event.get('task_id') in expected:
                    on_event(event)
            code = process.wait()
            if timed_out.is_set(): raise TimeoutError('图片处理超时，未完成项可手动重试')
            if code != 0 or seen != expected: raise RuntimeError('图片进程中断或结果不完整；已成功结果保留')
        finally:
            timer.cancel()
            if process.poll() is None: terminate()
            process.wait()
            process.stdout.close()


def completed_results(stdout: str, expected_ids: set[str]) -> dict[str, dict]:
    results = {}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("event") != "complete":
            continue
        task_id = event.get("task_id")
        if task_id not in expected_ids or task_id in results:
            raise ValueError("图片 worker 返回了重复或未知任务")
        result = event.get("result", {})
        if result.get("task_id") != task_id or result.get("task_status") != event.get("status"):
            raise ValueError("图片 worker 结果与事件状态不一致")
        if result.get("task_status") not in ("succeeded", "partial", "failed", "cancelled"):
            raise ValueError("图片 worker 返回未知结果状态")
        results[task_id] = result
    if set(results) != expected_ids:
        raise ValueError("图片 worker 未返回全部任务结果，不能视为完成")
    return results
