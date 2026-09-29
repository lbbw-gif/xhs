"""Account automation stays closed during the GUI migration.

There is deliberately no environment variable or CLI switch to reopen it.
Offline tests inject fake adapters; they must never unlock the real adapter.
"""

BLOCKED_REASON = '通用真实账号连接已停用；本次真实测试仅通过专用入口使用 4 号窗口，停在发布前。'


class RealAccountBlocked(ValueError):
    pass


def reject_real_account():
    raise RealAccountBlocked(BLOCKED_REASON)
