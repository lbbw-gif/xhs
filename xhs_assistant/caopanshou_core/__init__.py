"""Operator-only browser boundary. No imports, networking or launch on startup."""
from .readiness import BLOCKED_REASON, STATUS_TEXT, EvidenceMissing, require_ready

__all__ = ['BLOCKED_REASON', 'STATUS_TEXT', 'EvidenceMissing', 'require_ready']
