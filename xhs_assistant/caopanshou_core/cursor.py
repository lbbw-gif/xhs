"""ManualActions.show_cursor body, E02 offsets 28–262 and E04 const 9.

Mixin for the pending ManualActions implementation; requires an injected owner.
No browser lookup, constructor, transport or logging of page exception contents.
"""
from .page_scripts import CURSOR_SCRIPT


class CursorActions:
    def show_cursor(self, owner=None):
        owner = owner or self.owner
        # Original lookup is outside the run_js exception handler.
        if owner.ele('#__pointer__', timeout=.5):
            return
        try:
            owner.run_js(CURSOR_SCRIPT)
        except Exception:
            # Host adaptation: omit raw exception logging and chained contents.
            raise RuntimeError('网页自动化失败') from None
