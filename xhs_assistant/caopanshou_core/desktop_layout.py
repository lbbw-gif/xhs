"""Lazy OS geometry and stable publication slots; no effects until execution."""
from dataclasses import dataclass
from math import ceil, sqrt
from threading import Lock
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
    return WindowLayout(geometry,(geometry.available_width,geometry.available_height),
                        (work_area[0],work_area[1]))


def grid_layouts(workspace, sequences):
    sequences = tuple(sequences)
    if (not sequences or any(type(seq) is not int or seq <= 0 for seq in sequences)
            or len(set(sequences)) != len(sequences)):
        raise ValueError('排列窗口编号无效或重复')
    width, height = workspace.size
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
        raise ValueError('桌面可用区域无效')
    columns = ceil(sqrt(len(sequences)))
    rows = ceil(len(sequences) / columns)
    if width < columns or height < rows:
        raise ValueError('桌面空间不足，无法排列所选窗口')
    left, top = workspace.location
    layouts = {}
    for index, sequence in enumerate(sequences):
        row, col = divmod(index, columns)
        x0, x1 = col * width // columns, (col + 1) * width // columns
        y0, y1 = row * height // rows, (row + 1) * height // rows
        layouts[sequence] = WindowLayout(workspace.geometry, (x1-x0, y1-y0), (left+x0, top+y0))
    return layouts


class WindowLayoutPlan:
    """One immutable mode/target set per run; measure once, only when acquired."""
    def __init__(self, sequences, mode, *, measure=None):
        sequences = tuple(sequences)
        if (not sequences or any(type(seq) is not int or seq <= 0 for seq in sequences)
                or len(set(sequences)) != len(sequences) or mode not in ('tile', 'keep')):
            raise ValueError('浏览器排列设置或窗口编号无效')
        self.sequences = tuple(sorted(sequences))
        self.mode = mode
        self._measure = measure
        self._layouts = None
        self._lock = Lock()

    def get(self, sequence):
        if sequence not in self.sequences:
            raise ValueError('窗口不属于本批排列范围')
        if self.mode == 'keep':
            return None
        with self._lock:
            if self._layouts is None:
                self._layouts = grid_layouts((self._measure or measure_layout)(), self.sequences)
            return self._layouts[sequence]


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
