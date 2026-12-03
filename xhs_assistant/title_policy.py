"""Port of 编排台辅助 TitleLengthPolicy: user-measured, not an official algorithm."""
from PySide6.QtCore import QTextBoundaryFinder

LIMIT = 20
RULE = '沿用实测规则：中文及全角标点 1，表情 2，英文、数字、半角符号和空格 0.5；不自动截断。'
EMOJI_RANGES = ((0x1F000,0x1FAFF),(0x2600,0x27BF),(0x2194,0x2199),
                (0x23E9,0x23F3),(0x23F8,0x23FA),(0x25FB,0x25FE),(0x2B05,0x2B07))
EMOJI_POINTS = {0xFE0F,0x20E3,0xA9,0xAE,0x203C,0x2049,0x2122,0x2139,
                0x21A9,0x21AA,0x231A,0x231B,0x2328,0x23CF,0x24C2,0x25AA,
                0x25AB,0x25B6,0x25C0,0x2B1B,0x2B1C,0x2B50,0x2B55,0x3030,0x303D,0x3297,0x3299}


def graphemes(title):
    finder=QTextBoundaryFinder(QTextBoundaryFinder.Grapheme,title)
    encoded=title.encode('utf-16-le');previous=0
    while (end:=finder.toNextBoundary())>=0:
        chars=encoded[previous*2:end*2].decode('utf-16-le');previous=end
        yield chars


def is_emoji(cluster):
    return any(point in EMOJI_POINTS or any(a<=point<=b for a,b in EMOJI_RANGES)
               for point in map(ord, cluster))


def count_title(title):
    units=0
    for chars in graphemes(title):
        units+=4 if is_emoji(chars) else len(chars) if chars.isascii() else 2
    return units/2


def title_hint(title):
    value=count_title(title)
    return f'标题 {value:g}/20'+(' · 超限，请修改' if value>LIMIT else '')
