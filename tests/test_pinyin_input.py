import pytest
from xhs_assistant.pinyin_input import dictionary, graphemes
from xhs_assistant.browser_fill import FillError


def test_dictionary_selection_is_constrained_by_pinyin():
    engine = dictionary()
    assert engine.choose('lin', '林') == '林'
    with pytest.raises(FillError, match='没有对应候选'): engine.choose('ma', '林')


@pytest.mark.parametrize('text', ['👩🏻‍💻', '👨‍👩‍👧‍👦', '🇨🇳', '1️⃣', '❤️', 'e\u0301'])
def test_emoji_and_combining_marks_are_one_literal_segment(text):
    segments = dictionary().plan(text)
    assert len(segments) == 1 and segments[0].text == text and not segments[0].pinyin


def test_mixed_text_preserves_symbols_and_line_breaks():
    text = '四叶草(｡･ω･｡)ﾉ♡\r\n925银针 👩🏻‍💻\n#耳饰'
    segments = dictionary().plan(text)
    assert ''.join(s.text for s in segments) == text.replace('\r\n', '\n')
    assert next(s for s in segments if s.text == '四叶草').pinyin == 'siyecao'


def test_unknown_ideograph_and_controls_fail_preflight():
    for text in ['四叶草\U00031350', '正文\t正文']:
        with pytest.raises(FillError): dictionary().plan(text)
