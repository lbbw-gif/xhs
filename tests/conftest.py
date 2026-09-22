from pathlib import Path
from uuid import uuid4


def pytest_configure(config):
    # Isolate samples from system temp and never ask pytest to clean an existing user directory.
    if not config.option.basetemp:
        config.option.basetemp = str(Path(__file__).resolve().parents[1] / "artifacts" / ("pytest-" + uuid4().hex))
