from pathlib import Path
import shutil
import subprocess

import pytest


def test_chengfeng_ad_dom_and_worker_harness():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js is required for the isolated Chengfeng DOM harness')
    harness = Path(__file__).with_name('qianfan_ad_harness.cjs')
    subprocess.run([node, str(harness)], check=True, timeout=45)
