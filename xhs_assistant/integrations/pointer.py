"""Visible-page pointer movement through real browser mouse events."""
import math
from weakref import WeakKeyDictionary
from ..browser_fill import FillError

_positions = WeakKeyDictionary()

# Display actual browser events. This element never participates in hit testing.
_INSTALL = '''() => {
    if (window.__xhsPointer) return;
    const dot = document.createElement('div');
    dot.id = '__xhs-assistant-pointer'; dot.setAttribute('aria-hidden', 'true');
    dot.style.cssText = 'all:initial;position:fixed;left:0;top:0;width:10px;height:10px;'
      +'border-radius:50%;background:#ff453a;border:2px solid white;'
      +'box-shadow:0 0 0 3px #ff453a40;pointer-events:none!important;'
      +'z-index:2147483647;transform:translate(-50%,-50%);display:none;';
    document.documentElement.append(dot);
    const move = e => {dot.style.display='block';dot.style.left=e.clientX+'px';dot.style.top=e.clientY+'px';};
    const down = () => {dot.style.background='#ffb020';};
    const up = () => {dot.style.background='#ff453a';};
    document.addEventListener('mousemove',move,true);
    document.addEventListener('mousedown',down,true);
    document.addEventListener('mouseup',up,true);
    window.__xhsPointer = () => {
      document.removeEventListener('mousemove',move,true);
      document.removeEventListener('mousedown',down,true);
      document.removeEventListener('mouseup',up,true);
      dot.remove(); delete window.__xhsPointer;
    };
}'''


def remove_pointer(page):
    if not page.is_closed():
        page.evaluate('() => window.__xhsPointer?.()')
    _positions.pop(page, None)


def move_click(page, target, checkpoint=lambda: None, before_click=lambda: None):
    checkpoint()
    page.evaluate(_INSTALL)
    for attempt in range(3):
        if _move_attempt(page, target, checkpoint, before_click): return
        page.wait_for_timeout(80)
    raise FillError('目标位置持续变化或被遮挡，已停止点击。')


def _move_attempt(page, target, checkpoint, before_click):
    checkpoint()
    before_click()
    target.scroll_into_view_if_needed()
    box = target.bounding_box()
    if not box: raise FillError('目标控件不可见，已停止鼠标操作。')
    end = (box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    start = _positions.get(page, (0.0, 0.0))
    dx, dy = end[0]-start[0], end[1]-start[1]
    distance = math.hypot(dx, dy)
    bend = min(45, distance * .12)
    control = ((start[0]+end[0])/2 - dy/max(distance,1)*bend,
               (start[1]+end[1])/2 + dx/max(distance,1)*bend)
    for step in range(1, 25):
        if step % 4 == 1: checkpoint()
        t = step / 24; t = t*t*(3-2*t)
        point = ((1-t)**2*start[0]+2*(1-t)*t*control[0]+t*t*end[0],
                 (1-t)**2*start[1]+2*(1-t)*t*control[1]+t*t*end[1])
        page.mouse.move(*point); _positions[page] = point
        page.wait_for_timeout(12)
    checkpoint()
    # Refuse to click if scrolling, layout changes or an overlay moved the target.
    before_click()
    hit = target.evaluate('''(el,p)=>{const r=el.getBoundingClientRect();
        const hit=document.elementFromPoint(p[0],p[1]);
        return p[0]>=r.left&&p[0]<=r.right&&p[1]>=r.top&&p[1]<=r.bottom&&
          (hit===el||el.contains(hit));}''', list(end))
    if not hit: return False
    page.mouse.down()
    try: page.wait_for_timeout(45)
    finally: page.mouse.up()
    return True
