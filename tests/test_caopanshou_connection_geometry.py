import pytest

from xhs_assistant.caopanshou_core.connection_attempt import construct_page_attempt
from xhs_assistant.caopanshou_core.screen_geometry import calculate_geometry
from xhs_assistant.caopanshou_core.entry import bind_window
from xhs_assistant.caopanshou_core.readiness import EvidenceMissing


@pytest.mark.parametrize('width,target', [(1919, .5), (1920, .75), (1921, 1), (3839, 1), (3840, 1.5)])
def test_rect_thresholds_and_arithmetic(width, target):
    # E03 W2 432/482 subtraction, 496 division; nonzero/negative origins
    # distinguish these from the producer report's incorrect addition.
    result = calculate_geometry(raw_width=width, raw_height=2160,
                                screen_height=1440, work_area=(-200, 40, 1720, 1400))
    assert (result.available_width, result.available_height) == (1920, 1360)
    assert result.ratio == 1.5
    assert result.target_ratio == target


def test_zero_screen_height_does_not_invent_a_scale():
    with pytest.raises(ZeroDivisionError):
        calculate_geometry(raw_width=1920, raw_height=1080, screen_height=0,
                           work_area=(0, 0, 1920, 1080))


def test_one_connection_attempt_uses_source_fields_in_order():
    calls = []
    page = object()
    arguments = {'args': ['test-only']}
    class Options:
        def set_browser_path(self, value):
            calls.append(('path', value))
        def set_address(self, value):
            calls.append(('address', value))
    options = Options()
    def opened(profile, args):
        assert args is arguments
        calls.append(('open', profile))
        return {'data': {'driver': 'driver-value', 'http': 'http-value'}}
    def factory():
        calls.append(('options',))
        return options
    def create(**kwargs):
        assert kwargs == {'chromium_options': options}
        calls.append(('page',))
        return page
    assert construct_page_attempt('selected-id', arguments, open_browser=opened,
                                  options_factory=factory, page_factory=create) is page
    assert calls == [('open', 'selected-id'), ('options',), ('path', 'driver-value'),
                     ('address', 'http-value'), ('page',)]


@pytest.mark.parametrize('response,error', [(None, RuntimeError), ({}, RuntimeError),
    ({'success': False, 'msg': 'private-token'}, ConnectionError),
    ({'success': False, 'msg': ''}, RuntimeError), ({'success': True}, RuntimeError)])
def test_failed_attempt_is_not_retried_and_response_is_not_exposed(response, error):
    calls = []
    def opened(*args):
        calls.append(args)
        return response
    with pytest.raises(error) as exc:
        construct_page_attempt('selected-id', None, open_browser=opened,
                               options_factory=object, page_factory=object)
    assert len(calls) == 1
    assert 'private-token' not in str(exc.value)
    assert exc.value.__suppress_context__


@pytest.mark.parametrize('profile_id', [None, '', '  ', 4])
def test_missing_environment_never_opens_or_creates(profile_id):
    def forbidden(*args, **kwargs):
        pytest.fail('unexpected dependency call')
    with pytest.raises(ValueError):
        construct_page_attempt(profile_id, None, open_browser=forbidden,
                               options_factory=forbidden, page_factory=forbidden)


def test_unresolved_evidence_still_blocks_connection(monkeypatch):
    monkeypatch.setattr('xhs_assistant.caopanshou_core.readiness.MISSING_EVIDENCE',('unresolved',))
    with pytest.raises(EvidenceMissing):
        bind_window(4)
