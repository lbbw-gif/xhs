"""Core-only failure screenshots; never query a page from the host adapter."""
from pathlib import Path


class FailureDiagnostics:
    def __init__(self, folder):
        self.folder = Path(folder)

    def capture(self, page, stage):
        # Ignore arbitrary stage text as a filename: each execution owns folder.
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.folder / 'failure.png'
        page.get_screenshot(path=str(target))
        if not target.is_file():
            raise RuntimeError('失败截图未生成')
        return str(target)
