"""Existing-window preparation: bit_api.setup_browser/get_ratio, E02 cap08.

Dependencies are supplied by the caller. This module has no HTTP or browser
constructor and never creates an environment. No task interval is added here.
"""
import re


VERSION_URL = 'chrome://version/'
SCALE_PATTERN = r'--force-device-scale-factor=(\d+.?\d*) '


class WindowLifecycle:
    def __init__(self, *, lookup, connect, geometry, size, location, warning):
        self.lookup, self.connect = lookup, connect
        self.geometry, self.size, self.location = geometry, size, location
        self.warning = warning

    def acquire(self, job):
        # Host selection adaptation: revalidate both parts of the frozen target
        # for EVERY article, including same-window reuse. No implicit selection.
        if self.lookup(job.sequence) != job.profile_id:
            raise ValueError('窗口编号对应的环境 ID 已变化')
        page = self.connect(job.profile_id,
                            [f'--force-device-scale-factor={self.geometry.target_ratio}'])
        try:
            ratio = self._ratio(page)
            page.ratio = ratio
            # Source converts tuple -> ndarray then astype(int); Python int
            # preserves truncation toward zero for finite normal coordinates.
            size = [int(v * self.geometry.ratio / ratio) for v in self.size]
            loc = [int(v * self.geometry.ratio / ratio) for v in self.location]
            page.set.window.size(*size)
            page.set.window.location(*loc)
        except Exception:
            # setup_browser [94,740) catches Exception, then activates outside.
            self.warning('window_geometry_warning')
        page.set.activate()
        return page.tab

    def _ratio(self, page):
        version = page.new_tab(VERSION_URL, background=True)
        command = version('#command_line', timeout=1).text
        values = re.findall(SCALE_PATTERN, command)
        if not values:
            version.close()
            raise RuntimeError('未找到浏览器缩放比例')
        ratio = float(values[0])
        for tab in page.get_tabs(url=VERSION_URL):
            # Documented host safeguard: source closes all version tabs; never
            # close the selected primary tab and thereby tear down its window.
            primary = page.tab
            if (tab is primary or (getattr(tab,'tab_id',None) is not None
                                  and tab.tab_id == getattr(primary,'tab_id',None))):
                self.warning('primary_version_tab_preserved')
                continue
            tab.close()
        return ratio
