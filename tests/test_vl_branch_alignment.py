"""Offline regression checks for the two audited VL branch differences."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from xhs_assistant.vl_core.rpa_interaction import RpaInteractionEngine
from xhs_assistant.vl_core.rpa_platform_xhs import XhsRpa


def test_invalid_blocker_config_raises_before_page_script():
    page = SimpleNamespace(rect=SimpleNamespace(viewport_size_with_scrollbar=(800, 600)))
    engine = RpaInteractionEngine(page, fixed_blocker_selectors=('xhs-publish-btn', None))
    element = Mock()
    with pytest.raises(TypeError):
        engine._safe_bounds(element)
    element.run_js.assert_not_called()


def test_page_script_failure_still_falls_back_to_viewport():
    page = SimpleNamespace(rect=SimpleNamespace(viewport_size_with_scrollbar=(800, 600)))
    engine = RpaInteractionEngine(page, fixed_blocker_selectors=('xhs-publish-btn',))
    element = Mock()
    element.run_js.side_effect = RuntimeError('synthetic page failure')
    assert engine._safe_bounds(element) == dict(
        left=8., top=8., right=792., bottom=592., blockers=[], scoped=False)
    element.run_js.assert_called_once()


@pytest.mark.parametrize('selected', [True, False])
def test_location_style_uses_own_id_and_is_cleaned_on_both_outcomes(selected):
    page = Mock()
    app = XhsRpa(page, seq=4, task_config={'地点': '测试地点'}, sys_logger=Mock())
    app._reset_interaction_context = Mock()
    app._sleep_with_stop = Mock()
    app._find_visible_from_selectors = Mock(return_value=Mock())
    app._find_visible_dropdown_item = Mock(return_value=Mock())
    app._location_is_selected = Mock(return_value=selected)
    app.safe_scroll_and_click = Mock(side_effect=[True, selected] * 2)
    if selected:
        assert app.select_location() is True
    else:
        with pytest.raises(RuntimeError):
            app.select_location()
    scripts = [call.args[0] for call in page.run_js.call_args_list]
    assert len(scripts) == (2 if selected else 3)
    assert all('location-submenu-fix-style-4' in script for script in scripts)
    assert 'remove' in scripts[-1]
