"""Display-only grapheme diffs; Qt cursor positions use UTF-16 offsets."""
from difflib import SequenceMatcher
from PySide6.QtCore import QTextBoundaryFinder
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import QTextEdit

REMOVED = '#ffd7d7'
ADDED = '#cff2d6'
LEGEND = '红色：当前文案中删除 / 替换的内容；绿色：候选中新增 / 替换的内容'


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


def highlight(editor, spans, color,removed=False):
    selections = []
    for start, end in spans:
        item = QTextEdit.ExtraSelection()
        item.cursor = QTextCursor(editor.document())
        item.cursor.setPosition(start); item.cursor.setPosition(end, QTextCursor.KeepAnchor)
        item.format.setBackground(QColor(color)); item.format.setForeground(QColor('#253332'))
        item.format.setFontStrikeOut(removed or color == REMOVED)
        selections.append(item)
    editor.setExtraSelections(selections)


def paint_pair(left, right, enabled=True,monochrome=False):
    removed,added=('#e4e4e4','#f0f0f0') if monochrome else (REMOVED,ADDED)
    if hasattr(left, 'set_diff_topics'):
        from .topics import parse_topics
        a = set(parse_topics(left.toPlainText())); b = set(parse_topics(right.toPlainText()))
        left.set_diff_topics(a-b if enabled else set(), removed)
        right.set_diff_topics(b-a if enabled else set(), added)
    else:
        a, b = changed_ranges(left.toPlainText(), right.toPlainText()) if enabled else ([], [])
        highlight(left, a, removed,removed=True); highlight(right, b, added)
