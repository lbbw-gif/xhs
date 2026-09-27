"""Trajectory math and real Chromium events on a private, isolated page."""
import math
import random
from dataclasses import replace

import pytest
from test_xhs_page import chromium, page
from xhs_assistant.browser_fill import FillError
from xhs_assistant.integrations.pointer import move_click
from xhs_assistant.integrations.pointer_motion import plan, target_fraction, target_point


def test_large_target_spread_and_small_target_safe_insets():
    points = [target_point((0,0,140,44),target_fraction(random.Random(i))) for i in range(100)]
    assert all(21 <= x <= 119 and 7.92 <= y <= 36.08 for x,y in points)
    assert min(x for x,y in points) < 30 and max(x for x,y in points) > 110
    assert min(y for x,y in points) < 11 and max(y for x,y in points) > 33
    for width,height in [(22,22),(140,20),(2,2),(29,29),(140,44)]:
        for fraction in [(0,0),(1,1),(.5,.5)]:
            x,y=target_point((10,20,width,height),fraction)
            assert 10 < x < 10+width and 20 < y < 20+height
            if min(width,height)<=28:
                assert abs(x-(10+width/2)) <= .14*min(80,width)+1e-8
                assert abs(y-(20+height/2)) <= .14*min(50,height)+1e-8


def test_distance_size_easing_and_reproducibility():
    def motion(end, width=30):
        return plan((10, 10), end, width, random.Random(12), (1280, 720))
    short, long = motion((50, 40)), motion((1000, 600))
    assert long == motion((1000, 600))
    assert short.duration_ms < long.duration_ms
    assert motion((1000, 600), 10).duration_ms > motion((1000, 600), 70).duration_ms
    assert long.point(0) == (10, 10)
    assert long.point(1) == (1000, 600)
    points = [long.point(i/20) for i in range(21)]
    speeds = [math.dist(a, b) for a, b in zip(points, points[1:])]
    assert speeds[0] < max(speeds)/10 and speeds[-1] < max(speeds)/10
    for seed in range(100):
        path = plan((0, 0), (1279, 719), 5, random.Random(seed), (1280, 720))
        assert 120 <= path.duration_ms <= 850
        assert all(0 <= x < 1280 and 0 <= y < 720 for x, y in
                   (path.point(i/40) for i in range(41)))
    assert plan((0, 0), (1000, 600), 30, random.Random(1), (1280, 720)) != long


def setup(page, style='left:900px;top:500px;width:25px;height:25px'):
    page.set_content(f'<button id="target" style="position:absolute;{style}">+</button>')
    page.evaluate('''() => {window.events=[]; for(const name of ['mousemove','mousedown','mouseup','click'])
      document.addEventListener(name,e=>events.push({type:e.type,x:e.clientX,y:e.clientY,
        target:e.target.id,time:performance.now()}),true);}''')
    return page.locator('#target')


def test_late_adjustments_are_occasional_bounded_and_finish_at_target():
    motions = [plan((50, 50), (1100, 600), 20, random.Random(seed), (1280, 720))
               for seed in range(100)]
    adjusted = [m for m in motions if m.correction]
    assert 10 < len(adjusted) < 60
    assert len({round(m.duration_ms) for m in motions}) > 30
    assert len({tuple(round(v) for v in m.point(.6)) for m in motions}) > 30
    for motion in adjusted:
        plain = replace(motion, correction=0)
        assert motion.point(0) == motion.start and motion.point(1) == motion.end
        for i in range(101):
            assert math.dist(motion.point(i/100), plain.point(i/100)) <= 3.2+1e-8
        boundary = motion.correction_start
        assert math.dist(motion.point(boundary+1e-5), plain.point(boundary+1e-5)) < 1e-6
        assert math.dist(motion.point(1-1e-5), plain.point(1-1e-5)) < 1e-6
    for seed in range(30):
        short = plan((50, 50), (80, 80), 20, random.Random(seed), (1280, 720))
        assert short.correction == 0


def test_adjustments_near_viewport_edges_stay_inside():
    for seed in range(50):
        for start, end in [((0, 0), (1200, 1)), ((1279, 719), (1278, 1))]:
            motion = plan(start, end, 10, random.Random(seed), (1280, 720))
            assert motion.point(1) == end
            for i in range(101):
                x, y = motion.point(i/100)
                assert 0 <= x < 1280 and 0 <= y < 720


@pytest.mark.parametrize('zoom,top', [(1, 500), (1.25, 1100), (.8, 500)])
def test_small_target_scroll_zoom_repeated_clicks(page, zoom, top):
    target = setup(page, f'left:700px;top:{top}px;width:20px;height:20px')
    page.evaluate('(z)=>document.body.style.zoom=z', zoom)
    for seed in range(3):
        move_click(page, target, rng=random.Random(seed))
    events = page.evaluate('events')
    for name in ('mousedown', 'mouseup', 'click'):
        selected = [e for e in events if e['type'] == name]
        assert len(selected) == 3 and all(e['target'] == 'target' for e in selected)


@pytest.mark.parametrize('failure', ['covered', 'disabled', 'late_cover'])
def test_no_click_on_covered_or_disabled_target(page, failure):
    target = setup(page)
    overlay = "document.body.insertAdjacentHTML('beforeend','<div style=\"position:fixed;inset:0;z-index:99\"></div>')"
    if failure == 'disabled': target.evaluate('e=>e.disabled=true')
    elif failure == 'covered': page.evaluate(overlay)
    else: page.evaluate("document.addEventListener('mousemove',()=>{"+overlay+"},{once:true})")
    with pytest.raises(FillError): move_click(page, target, rng=random.Random(2))
    assert not page.evaluate("events.some(e=>e.type==='mousedown')")


def test_stop_in_settle_and_release_after_down(page):
    target = setup(page)
    def stop_at_landing():
        if page.evaluate("events.some(e=>e.type==='mousemove'&&e.target==='target')"):
            raise FillError('stop')
    with pytest.raises(FillError, match='stop'):
        move_click(page, target, stop_at_landing, rng=random.Random(1))
    assert not page.evaluate("events.some(e=>e.type==='mousedown')")
    def stop_after_down():
        if page.evaluate("events.some(e=>e.type==='mousedown')"):
            raise FillError('stop')
    with pytest.raises(FillError, match='stop'):
        move_click(page, target, stop_after_down, rng=random.Random(1))
    assert page.evaluate("events.filter(e=>e.type==='mousedown').length") == 1
    assert page.evaluate("events.filter(e=>e.type==='mouseup').length") == 1


def test_real_mouse_position_used_for_next_motion(page):
    target = setup(page)
    move_click(page, target, rng=random.Random(1))
    page.mouse.move(100, 200)
    page.evaluate('events=[]')
    move_click(page, target, rng=random.Random(1))
    first = page.evaluate("events.find(e=>e.type==='mousemove')")
    assert math.dist((first['x'], first['y']), (100, 200)) < 5


def test_guard_changes_geometry_before_final_hit_test(page):
    target = setup(page)
    calls = 0
    def guard():
        nonlocal calls
        calls += 1
        if calls == 2: target.evaluate("e=>e.style.left='500px'")
    move_click(page, target, before_click=guard, rng=random.Random(1))
    assert calls >= 4
    assert page.evaluate("events.filter(e=>e.type==='click'&&e.target==='target').length") == 1
