"""Display-only grapheme diffs; Qt cursor positions use UTF-16 offsets."""
import re
from difflib import SequenceMatcher
from PySide6.QtCore import QTextBoundaryFinder
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import QTextEdit

REMOVED = '#ffd7d7'
ADDED = '#cff2d6'
REVIEW = '#ffe8a3'
LEGEND = '红色：当前文案中删除 / 替换的内容；绿色：候选中新增 / 替换的内容；浅黄：待核对的价格 / 售后 / 促销词'

REVIEW_PATTERN = re.compile(
    r'[¥￥]\s*\d+(?:\.\d+)?(?:\s*[-~～]\s*\d+(?:\.\d+)?)?'
    r'|\d+(?:\.\d+)?\s*\+?\s*(?:元|块钱|块|[rR](?![a-zA-Z])|💰)'
    r'|[一二两三四五六七八九十几百千]+(?:来|多|几)?(?:元|块钱|块)'
    r'|百元(?:以内|内|出头)'
    r'|低价|特价|券后|优惠券|折扣'
    r'|运费险|包邮|免邮|不要邮费|七天无理由(?:退货|退换)?|7天无理由(?:退货|退换)?|退换无忧|质检'
    r'|清仓|少量库存|库存(?:不多|告急|有限|紧张)|拍一发二|买一送一|限时(?:特惠|折扣|秒杀)?'
)


def _utf16_offset(text, index):
    return len(text[:index].encode('utf-16-le')) // 2


def review_ranges(text):
    if not text:
        return []
    return [(_utf16_offset(text, match.start()), _utf16_offset(text, match.end()))
            for match in REVIEW_PATTERN.finditer(text)]


def tokens(text):
    encoded = text.encode('utf-16-le')
    finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, text)
    offsets = [0]; parts = []
    while (end := finder.toNextBoundary()) >= 0:
        parts.append(encoded[offsets[-1]*2:end*2].decode('utf-16-le'))
        offsets.append(end)
    return parts, offsets


def changed_ranges(left, right):
    a, ao = tokens(left); b, bo = tokens(right)
    start = 0; ae = len(a); be = len(b)
    while start < min(ae, be) and a[start] == b[start]: start += 1
    while ae > start and be > start and a[ae-1] == b[be-1]: ae -= 1; be -= 1
    if (ae-start)*(be-start) > 2_000_000:
        return ([(ao[start], ao[ae])] if ae > start else [],
                [(bo[start], bo[be])] if be > start else [])
    removed = []; added = []
    for tag, i, j, k, l in SequenceMatcher(None, a[start:ae], b[start:be], autojunk=False).get_opcodes():
        if tag == 'equal': continue
        if i != j: removed.append((ao[start+i], ao[start+j]))
        if k != l: added.append((bo[start+k], bo[start+l]))
    return removed, added


def _selection(editor, start, end, color):
    item = QTextEdit.ExtraSelection()
    item.cursor = QTextCursor(editor.document())
    item.cursor.setPosition(start); item.cursor.setPosition(end, QTextCursor.KeepAnchor)
    item.format.setBackground(QColor(color)); item.format.setForeground(QColor('#253332'))
    item.format.setFontStrikeOut(color == REMOVED)
    return item


def highlight(editor, spans, color, extra=None):
    selections = [_selection(editor, start, end, color) for start, end in spans]
    for extra_spans, extra_color in (extra or ()):
        selections.extend(_selection(editor, start, end, extra_color) for start, end in extra_spans)
    editor.setExtraSelections(selections)


def paint_pair(left, right, enabled=True):
    if hasattr(left, 'set_diff_topics'):
        from .topics import parse_topics
        a = set(parse_topics(left.toPlainText())); b = set(parse_topics(right.toPlainText()))
        left.set_diff_topics(a-b if enabled else set(), REMOVED)
        right.set_diff_topics(b-a if enabled else set(), ADDED)
    else:
        a, b = changed_ranges(left.toPlainText(), right.toPlainText()) if enabled else ([], [])
        review = review_ranges(right.toPlainText()) if enabled else []
        highlight(left, a, REMOVED)
        highlight(right, b, ADDED, extra=[(review, REVIEW)] if review else None)
