"""E02 ManualActions bodies and A6 MRO/signatures, with original dependencies.

Only methods reached by the image workflow are reconstructed. No manual_type
substitute: title/body use element.input and topics inherit Actions.type.
Imports do not construct a browser or contact an environment.
"""
import time
import numpy as np
from DrissionPage._units.actions import Actions
from DrissionPage._base.base import BaseElement

from .cursor import CursorActions


def _steps(distance, speed):
    if distance == 0:
        return []
    sign = 1 if distance > 0 else -1
    # Source includes the remainder even when zero.
    return [sign * speed] * int(abs(distance) // speed) + [sign * (abs(distance) % speed)]


class ManualActions(CursorActions, Actions):
    def sleep(self, second=(.4, .6)):
        if isinstance(second, (int, float)):
            time.sleep(second)
        elif isinstance(second, (tuple, list)):
            time.sleep(np.random.uniform(*second))
        return self

    def manual_scroll(self, delta_y=0, delta_x=0, speed=50, on_ele=None):
        for step in _steps(delta_y, speed):
            self.scroll(float(step), on_ele=on_ele)
        for step in _steps(delta_x, speed):
            self.scroll(0, float(step), on_ele=on_ele)
        return self

    def manual_to_see(self, loc_or_ele, where='center', offset=None, speed=40, on_ele=None):
        if isinstance(loc_or_ele, str):
            e = self.owner.ele(loc_or_ele)
        elif isinstance(loc_or_ele, BaseElement):
            e = loc_or_ele
        else:
            raise TypeError('loc_or_ele参数必须是字符串或元素对象')
        if e == None:
            raise ValueError('元素不存在')
        offset = offset or (0, 0)
        if on_ele:
            self.manual_move_to(on_ele)
            rect = on_ele.run_js('return this.getBoundingClientRect();')
            parent = tuple(rect[key] for key in ('x', 'y', 'width', 'height'))
        else:
            parent = (0, 0) + tuple(self.owner.run_js('return [window.innerWidth, window.innerHeight]'))
        pos = np.array(e.rect.viewport_midpoint)
        size = e.rect.size
        if where in ('top', 'bottom'):
            where += '_'
        elif where in ('left', 'right'):
            where = '_' + where
        elif where == 'center':
            where = 'center_center'
        mode_y, mode_x = where.replace('-', '_').split('_')
        x, y = pos
        if mode_x == 'left':
            x = parent[0] + size[0] / 2
        elif mode_x == 'right':
            x = parent[0] + parent[2] - size[0] / 2
        elif mode_x == 'center':
            x = parent[0] + parent[2] / 2
        if mode_y == 'top':
            y = parent[1] + size[1] / 2
        elif mode_y == 'bottom':
            y = parent[1] + parent[3] - size[1] / 2
        elif mode_y == 'center':
            y = parent[1] + parent[3] / 2
        h_distance, v_distance = pos - np.array((x, y)) + np.array(offset)
        for step in _steps(v_distance, speed):
            self.scroll(float(step), on_ele=on_ele)
        e.wait.stop_moving()
        for step in _steps(h_distance, speed):
            self.scroll(0, float(step), on_ele=on_ele)
        e.wait.stop_moving()
        return self

    def manual_move_to(self, ele_or_loc=None, offset=None, v=3000,
                       accurate_ends=False, where='center'):
        p0 = np.array([self.curr_x, self.curr_y], float)
        stop = ele_or_loc
        if stop is None and offset is not None:
            p2 = np.array([p0[0] + offset[0], p0[1] + offset[1]])
        elif stop is not None:
            element = None
            if isinstance(stop, str):
                element = self.owner.ele(stop)
                if element == None:
                    raise ValueError(f'元素不存在{element.args}')
            elif isinstance(stop, BaseElement):
                element = stop
            if element is not None:
                if not element.states.is_whole_in_viewport:
                    self.manual_to_see(element, where=where)
                    time.sleep(.5)
                    if not element.states.is_in_viewport:
                        raise ValueError('元素不在视图内')
                p2 = np.array(element.rect.viewport_midpoint, float)
            else:
                p2 = np.array(stop)
            if offset:
                p2 += np.array(offset)
        else:
            raise ValueError
        d = ((p2 - p0) ** 2).sum() ** .5
        p1 = p0 if np.random.random() < .5 else p2
        p1 = p1 + np.random.normal(size=2) * d / 10
        t = np.linspace(0, 1, max(int(d / v / .01), 2))
        curve = ((1-t)**2)[:, np.newaxis]*p0 + 2*(1-t)[:, np.newaxis]*t[:, np.newaxis]*p1 + (t**2)[:, np.newaxis]*p2
        t *= d / v
        x, y = curve[:].T
        x += np.random.randint(0, 5, x.shape[0])
        y += np.random.randint(0, 5, y.shape[0])
        if accurate_ends:
            x[0], y[0] = p0
            x[-1], y[-1] = p2
        for xx, yy, tt in zip(x[1:]-x[:-1], y[1:]-y[:-1], t[1:]-t[:-1]):
            self.move(xx, yy, tt)
        return self
