from pathlib import Path
from uuid import uuid4


def pytest_configure(config):
    # Isolate samples from system temp and never ask pytest to clean an existing user directory.
    if not config.option.basetemp:
        config.option.basetemp = str(Path(__file__).resolve().parents[1] / "artifacts" / ("pytest-" + uuid4().hex))


import pytest


@pytest.fixture(autouse=True)
def dispose_qt_test_windows_on_gui_thread():
    """Closed test windows must not survive to a later worker's cyclic GC."""
    yield
    import gc
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app:
        for widget in app.topLevelWidgets():
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()
