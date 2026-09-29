from unittest.mock import Mock

import pytest

from xhs_assistant.development_safety import RealAccountBlocked
from xhs_assistant.integrations.bitbrowser import BitBrowser
from xhs_assistant.integrations.xhs_page import XhsAdapter


@pytest.mark.parametrize('operation', ['profiles', 'running', 'probe', 'open_selected', 'open_profile'])
def test_real_bitbrowser_rejected_before_transport(operation):
    client = BitBrowser()
    client.opener = Mock()
    args = (1,) if operation == 'open_selected' else (('example',) if operation == 'open_profile' else ())
    with pytest.raises(RealAccountBlocked):
        getattr(client, operation)(*args)
    client.opener.open.assert_not_called()


def test_adapter_cannot_bypass_gate_by_replacing_bit_api(monkeypatch):
    open_profile = Mock(return_value='http://127.0.0.1:9999')
    monkeypatch.setattr(BitBrowser, 'open_profile', open_profile)
    with pytest.raises(RealAccountBlocked):
        with XhsAdapter().browser('http://127.0.0.1:54345', 'fake'):
            pytest.fail('must not enter browser context')
    open_profile.assert_not_called()


def test_python_network_and_browser_launch_blocked():
    import socket
    from playwright.sync_api import BrowserType
    with socket.socket() as sock:
        with pytest.raises(RuntimeError, match='普通测试禁止'):
            sock.connect(('127.0.0.1', 54345))
    with pytest.raises(RuntimeError, match='普通测试禁止'):
        BrowserType.launch(None)


def test_legacy_probe_rejected_before_reading_files(tmp_path):
    from scripts.probe_pinyin_composition import run
    with pytest.raises(RuntimeError, match='探测已停用'):
        run('http://127.0.0.1:1234', tmp_path, '测试')
    assert not list(tmp_path.iterdir())
