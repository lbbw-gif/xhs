"""Offline parsing of user-entered BitBrowser sequence lists."""
import re
import unicodedata


def parse_sequences(text):
    text = unicodedata.normalize('NFKC', text).strip()
    if not text:
        return []
    text = re.sub(r'\s*([~～\-–—至])\s*', '~', text)
    parts = re.split(r'[,，、;；\s]+', text)
    result = set()
    for part in parts:
        if not re.fullmatch(r'[0-9]+(?:~[0-9]+)?', part):
            raise ValueError('请输入序号或范围，例如 1、1~4、1,3,4；留空解除绑定。')
        ends = [int(v) for v in part.split('~')]
        first, last = ends[0], ends[-1]
        if not 0 < first <= last <= 2147483647:
            raise ValueError('序号必须为正整数，范围应从小到大填写。')
        if last-first >= 100:
            raise ValueError('一个赛道最多绑定 100 个窗口。')
        result.update(range(first, last+1))
        if len(result) > 100:
            raise ValueError('一个赛道最多绑定 100 个窗口。')
    return sorted(result)


def format_sequences(values):
    return '、'.join(map(str, values))
