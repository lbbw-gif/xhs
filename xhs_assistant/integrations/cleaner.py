"""Adapt the existing legacy worker protocol. Never infer success from exit code alone."""
from __future__ import annotations
import json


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
