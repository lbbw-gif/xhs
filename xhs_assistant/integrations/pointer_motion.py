"""Distance-aware browser pointer motion; deterministic with an injected RNG."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Motion:
    start: tuple
    control1: tuple
    control2: tuple
    end: tuple
    duration_ms: float
    acceleration: float
    settle_ms: float
    hold_ms: float
    correction: float
    correction_start: float
    viewport: tuple

    def point(self, fraction):
        t = min(1., max(0., fraction)) ** self.acceleration
        t = t*t*t*(10 + t*(-15 + 6*t))
        u = 1-t
        base = tuple(u**3*self.start[i] + 3*u*u*t*self.control1[i]
                     + 3*u*t*t*self.control2[i] + t**3*self.end[i] for i in (0, 1))
        # One smooth, bounded late adjustment, fading fully before landing.
        # Its value and slope are zero at both ends; never add frame-wise noise.
        progress = (fraction-self.correction_start)/(1-self.correction_start)
        offset = self.correction * math.sin(math.pi*progress)**2 if 0 < progress < 1 else 0.
        dx, dy = self.end[0]-self.start[0], self.end[1]-self.start[1]
        distance = max(1., math.hypot(dx, dy))
        normal = (-dy/distance, dx/distance)
        return tuple(min(self.viewport[i]-.5, max(0., base[i]+normal[i]*offset)) for i in (0, 1))


def plan(start, end, target_width, rng, viewport):
    dx, dy = end[0]-start[0], end[1]-start[1]
    distance = math.hypot(dx, dy)
    width = max(4., min(80., target_width))
    duration = (120 + 105*math.log2(1+distance/width))*rng.uniform(.85, 1.15)
    bend = rng.uniform(-1., 1.) * min(36., distance*.08)
    normal = (-dy/max(distance, 1), dx/max(distance, 1))
    def control(along, curve):
        return (min(viewport[0]-.5, max(0., start[0]+dx*along+normal[0]*curve)),
                min(viewport[1]-.5, max(0., start[1]+dy*along+normal[1]*curve)))
    # Some paths change curvature instead of always bowing to one side.
    end_bend = bend*rng.uniform(.4, 1.2)*(-1 if rng.random() < .3 else 1)
    correction = 0.
    if distance > 100 and rng.random() < .35:
        correction = rng.choice((-1, 1))*rng.uniform(.4, 1)*min(5., distance*.012, width*.16)
        duration += rng.uniform(35, 75)
    return Motion(start, control(rng.uniform(.22,.4), bend),
                  control(rng.uniform(.62,.8), end_bend), end,
                  min(850., max(120., duration)), rng.uniform(.8,1.25),
                  rng.uniform(65,130), rng.uniform(55,100), correction,
                  rng.uniform(.55,.68), tuple(viewport))


def target_fraction(rng):
    return (rng.random(), rng.random())


def target_point(box, fraction):
    """Spread ordinary targets inside an inset rectangle; keep tiny targets tight."""
    x, y, width, height = box
    if min(width, height) <= 28:
        return (x+width/2+(fraction[0]-.5)*.28*min(80,width),
                y+height/2+(fraction[1]-.5)*.28*min(50,height))
    inset_x = max(8., width*.15)
    inset_y = max(6., height*.18)
    return (x+inset_x+fraction[0]*(width-2*inset_x),
            y+inset_y+fraction[1]*(height-2*inset_y))
