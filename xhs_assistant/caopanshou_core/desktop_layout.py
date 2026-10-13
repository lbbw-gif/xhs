"""Lazy OS geometry, E03 RECT measurements; serial host uses one work-area slot."""
from dataclasses import dataclass
from .screen_geometry import calculate_geometry


@dataclass(frozen=True)
class WindowLayout:
    geometry: object
    size: tuple
    location: tuple


def layout_from_measurements(*, raw_width, raw_height, screen_height, work_area):
    geometry=calculate_geometry(raw_width=raw_width,raw_height=raw_height,
                                screen_height=screen_height,work_area=work_area)
    if geometry.available_width <= 0 or geometry.available_height <= 0:
        raise ValueError('桌面可用区域无效')
    # Explicit host adaptation: a single serial work-area slot, no concurrent
    # task manager slots, reservations or source scheduling intervals.
    return WindowLayout(geometry,(geometry.available_width,geometry.available_height),
                        (work_area[0],work_area[1]))


def measure_layout():
    import ctypes
    from ctypes import wintypes
    user=ctypes.windll.user32
    gdi=ctypes.windll.gdi32
    user.GetDC.argtypes=[wintypes.HWND];user.GetDC.restype=wintypes.HDC
    user.ReleaseDC.argtypes=[wintypes.HWND,wintypes.HDC]
    gdi.GetDeviceCaps.argtypes=[wintypes.HDC,ctypes.c_int]
    dc=user.GetDC(None)
    if not dc:raise OSError('无法读取桌面尺寸')
    try:
        raw_width=gdi.GetDeviceCaps(dc,118)
        raw_height=gdi.GetDeviceCaps(dc,117)
    finally:
        user.ReleaseDC(None,dc)
    rect=wintypes.RECT()
    if not user.SystemParametersInfoW(48,0,ctypes.byref(rect),0):
        raise OSError('无法读取桌面工作区')
    return layout_from_measurements(raw_width=raw_width,raw_height=raw_height,
        screen_height=user.GetSystemMetrics(1),
        work_area=(rect.left,rect.top,rect.right,rect.bottom))
