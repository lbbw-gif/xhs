"""Pure RECT calculations from E03 W2 class-body offsets 388–566.

OS measurement is intentionally supplied by the caller; importing this module
does not measure the desktop, load Windows libraries, or contact a browser.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ScreenGeometry:
    available_width: int
    available_height: int
    ratio: float
    target_ratio: float


def calculate_geometry(*, raw_width, raw_height, screen_height, work_area):
    left, top, right, bottom = work_area
    # W2 raw BINARY_OP operands: 432/482 = 10 (-); 496 = 11 (/).
    ratio = round(raw_height / screen_height, 2)
    if raw_width < 1920:
        target_ratio = 0.5
    elif raw_width == 1920:
        target_ratio = 0.75
    elif raw_width < 3840:
        target_ratio = 1
    else:
        target_ratio = 1.5
    return ScreenGeometry(right - left, bottom - top, ratio, target_ratio)
