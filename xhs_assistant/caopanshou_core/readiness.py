"""Core availability; availability never connects a browser on startup."""

MISSING_EVIDENCE = ()  # E04 supplied all three previously truncated scripts.
BLOCKED_REASON = ''
STATUS_TEXT = '操盘手发布核心 · 请先连接所选窗口，再选择仅填写或发布。'


class EvidenceMissing(ValueError):
    pass


def require_ready():
    if MISSING_EVIDENCE:
        raise EvidenceMissing('操盘手核心缺少必要证据：' + '、'.join(MISSING_EVIDENCE))
