"""Visible-page pointer movement through real browser mouse events."""
import random
import time
from ..browser_fill import FillError
from .pointer_motion import plan, target_fraction, target_point

# Display actual browser events. This element never participates in hit testing.
_INSTALL = '''() => {
    if (window.__xhsPointer && window.__xhsPointerState?.version === 2) return;
    window.__xhsPointer?.();
    const state = {version: 2, x: null, y: null};
    window.__xhsPointerState = state;
    const dot = document.createElement('div');
    dot.id = '__xhs-assistant-pointer'; dot.setAttribute('aria-hidden', 'true');
    dot.style.cssText = 'all:initial;position:fixed;left:0;top:0;width:10px;height:10px;'
      +'border-radius:50%;background:#ff453a;border:2px solid white;'
      +'box-shadow:0 0 0 3px #ff453a40;pointer-events:none!important;'
      +'z-index:2147483647;transform:translate(-50%,-50%);display:none;';
    document.documentElement.append(dot);
    const move = e => {state.x=e.clientX;state.y=e.clientY;
      dot.style.display='block';dot.style.left=e.clientX+'px';dot.style.top=e.clientY+'px';};
    const down = () => {dot.style.background='#ffb020';};
    const up = () => {dot.style.background='#ff453a';};
    document.addEventListener('mousemove',move,true);
    document.addEventListener('mousedown',down,true);
    document.addEventListener('mouseup',up,true);
    window.__xhsPointer = () => {
      document.removeEventListener('mousemove',move,true);
      document.removeEventListener('mousedown',down,true);
      document.removeEventListener('mouseup',up,true);
      dot.remove(); delete window.__xhsPointer; delete window.__xhsPointerState;
    };
}'''


def remove_pointer(page):
    if not page.is_closed():
        page.evaluate('() => window.__xhsPointer?.()')


def move_click(page, target, checkpoint=lambda: None, before_click=lambda: None, *, rng=None):
    rng = rng or random.Random()
    checkpoint()
    page.evaluate(_INSTALL)
    fraction = target_fraction(rng)
    for attempt in range(3):
        if _move_attempt(page, target, checkpoint, before_click, rng, fraction): return
        _pause(page, 80, checkpoint)
    raise FillError('目标位置持续变化或被遮挡，已停止点击。')


def _pause(page, duration, checkpoint):
    deadline = time.monotonic() + duration/1000
    while time.monotonic() < deadline:
        checkpoint()
        page.wait_for_timeout(min(50, max(0, (deadline-time.monotonic())*1000)))


def _box(page, target):
    box = target.bounding_box()
    if not box: raise FillError('目标控件不可见，已停止鼠标操作。')
    if target.evaluate("e=>e.matches(':disabled') || e.getAttribute('aria-disabled')==='true'"):
        raise FillError('目标控件已禁用，已停止点击。')
    viewport = page.evaluate('() => [innerWidth,innerHeight]')
    x, y = max(0, box['x']), max(0, box['y'])
    width = min(viewport[0], box['x']+box['width'])-x
    height = min(viewport[1], box['y']+box['height'])-y
    if width < 1 or height < 1: raise FillError('目标不在可点击区域，已停止点击。')
    return (x, y, width, height), viewport


def _move_attempt(page, target, checkpoint, before_click, rng, fraction):
    checkpoint()
    before_click()
    target.scroll_into_view_if_needed()
    _pause(page, 60, checkpoint)
    box, viewport = _box(page, target)
    end = target_point(box, fraction)
    state = page.evaluate('() => window.__xhsPointerState')
    start = (state['x'] or 0., state['y'] or 0.)
    motion = plan(start, end, min(box[2:]), rng, viewport)
    started = time.monotonic()
    checked = started
    while True:
        now = time.monotonic()
        if now-checked >= .075:
            checkpoint()
            checked = time.monotonic()
        fraction_done = min(1., (time.monotonic()-started)*1000/motion.duration_ms)
        page.mouse.move(*motion.point(fraction_done))
        if fraction_done >= 1: break
        # Mouse dispatch itself can take a frame. Avoid adding a fixed delay
        # after every event and stretching all paths to the same slow template.
        page.wait_for_timeout(max(0, 16-(time.monotonic()-now)*1000))
    _pause(page, motion.settle_ms, checkpoint)
    # Refuse to click if scrolling, layout changes or an overlay moved the target.
    checkpoint()
    before_click()
    current, _ = _box(page, target)
    if any(abs(a-b)>2 for a,b in zip(current,box)): return False
    hit = target.evaluate('''(el,p)=>{const r=el.getBoundingClientRect();
        const hit=document.elementFromPoint(p[0],p[1]);
        return p[0]>=r.left&&p[0]<=r.right&&p[1]>=r.top&&p[1]<=r.bottom&&
          (hit===el||el.contains(hit));}''', list(end))
    if not hit: return False
    page.mouse.down()
    try: page.wait_for_timeout(motion.hold_ms)
    finally: page.mouse.up()
    checkpoint()
    return True
