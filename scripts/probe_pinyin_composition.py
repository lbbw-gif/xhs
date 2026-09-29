"""Isolated prototype: dictionary decoding + Chromium IME composition.

This is an automated input method, not Windows IME or human input.
Only creates its own local test page; never edits publishing pages.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Entry:
    word: str
    pinyin: str
    frequency: float


class DictionaryIME:
    def __init__(self, path: Path):
        self.by_pinyin = defaultdict(list)
        self.by_word = defaultdict(list)
        for line in path.read_text(encoding='utf-16').splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            entry = Entry(parts[0], ''.join(parts[3:]).lower(), float(parts[1]))
            self.by_pinyin[entry.pinyin].append(entry)
            self.by_word[entry.word].append(entry)
        for entries in self.by_pinyin.values():
            entries.sort(key=lambda e: -e.frequency)
        self.max_word_length = max(map(len, self.by_word))

    def candidates(self, pinyin: str) -> list[str]:
        # Decoder receives only pinyin, never the desired Chinese text.
        return list(dict.fromkeys(e.word for e in self.by_pinyin.get(pinyin, [])))

    def choose(self, pinyin: str, expected: str) -> tuple[str, int]:
        candidates = self.candidates(pinyin)
        if expected not in candidates:
            raise ValueError(f'No dictionary candidate for {pinyin}: {expected}')
        index = candidates.index(expected)
        return candidates[index], index

    def plan(self, text: str) -> list[dict]:
        """Longest dictionary word first. Unknown Hanzi fail before any input."""
        plan = []
        pos = 0
        while pos < len(text):
            for length in range(min(self.max_word_length, len(text) - pos), 0, -1):
                word = text[pos:pos + length]
                if word in self.by_word:
                    entry = max(self.by_word[word], key=lambda e: e.frequency)
                    decoded, index = self.choose(entry.pinyin, word)
                    plan.append(dict(text=decoded, pinyin=entry.pinyin, candidate_index=index))
                    pos += length
                    break
            else:
                ch = text[pos]
                if '\u3400' <= ch <= '\u9fff' or ord(ch) >= 0x20000:
                    raise ValueError(f'Character missing from dictionary: {ch}')
                plan.append(dict(text=ch, pinyin=None))
                pos += 1
        return plan


HTML = '''<!doctype html><meta charset="utf-8"><title>拼音组合输入原型</title>
<style>body{font:20px sans-serif;margin:40px;color:#17202a}textarea{width:90%;height:150px;font:30px sans-serif}pre{font:15px monospace;white-space:pre-wrap}</style>
<h1>拼音组合输入原型</h1><p>公开词库解码 → 内部候选选择 → 浏览器组合提交。自动化输入，不是系统输入法。</p>
<textarea id="editor" aria-label="组合输入测试"></textarea><pre id="status"></pre>
<script>window.events=[];for(const t of ['compositionstart','compositionupdate','compositionend','beforeinput','input','paste'])editor.addEventListener(t,e=>events.push({type:e.type,data:e.data,inputType:e.inputType,isComposing:e.isComposing,isTrusted:e.isTrusted,value:editor.value,time:performance.now()}));</script>'''


def run(endpoint: str, output: Path, text: str, delay_ms: int = 100):
    raise RuntimeError('真实浏览器探测已停用。请改用自行创建临时浏览器的隔离测试。')
    from playwright.sync_api import sync_playwright
    from PIL import Image
    from io import BytesIO

    if urlsplit(endpoint).hostname not in ('127.0.0.1', 'localhost'):
        raise ValueError('Only a local browser is supported')
    dictionary = output / 'rawdict_utf16_65105_freq.txt'
    engine = DictionaryIME(dictionary)
    plan = engine.plan(text)  # All candidates must exist before opening a page.
    html = output / 'demo.html'
    html.write_text(HTML, encoding='utf-8')
    uri = html.resolve().as_uri()
    frames = []
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(endpoint)
        page = browser.contexts[0].new_page()
        page.goto(uri)
        page.bring_to_front()
        field = page.locator('#editor')
        field.click()
        cdp = page.context.new_cdp_session(page)
        committed = ''

        def guard():
            if page.url != uri or not page.evaluate("document.activeElement.id === 'editor'"):
                raise RuntimeError('Test page or editor focus changed; input stopped')

        def frame():
            frames.append(Image.open(BytesIO(page.screenshot())).convert('RGB'))

        for item in plan:
            guard()
            if field.input_value() != committed:
                raise RuntimeError('Unexpected edit; input stopped')
            code = item['pinyin']
            if code:
                for length in range(1, len(code) + 1):
                    guard()
                    cdp.send('Input.imeSetComposition', dict(
                        text=code[:length], selectionStart=length, selectionEnd=length))
                    page.wait_for_timeout(delay_ms)
                    frame()
                # Decode again at commit. There is no direct fallback for missing candidates.
                decoded, index = engine.choose(code, item['text'])
                page.locator('#status').evaluate('(el,t)=>el.textContent=t',
                    f'{code} → {decoded} (dictionary candidate {index + 1})')
                guard()
                cdp.send('Input.insertText', {'text': decoded})
            else:
                cdp.send('Input.insertText', {'text': item['text']})
            committed += item['text']
            if field.input_value() != committed:
                raise RuntimeError('Composition commit mismatch')
            page.wait_for_timeout(delay_ms * 2)
            frame()
        evidence = dict(text=text, actual=field.input_value(), plan=plan,
                        dictionary_sha256=hashlib.sha256(dictionary.read_bytes()).hexdigest(),
                        method='dictionary decoding + CDP composition; not OS IME',
                        events=page.evaluate('window.events'))
        (output / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
        page.screenshot(path=str(output / 'result.png'))
        # Disconnect only; leave the user's browser and our result page open.
    frames[0].save(output / 'demo.gif', save_all=True, append_images=frames[1:], duration=delay_ms, loop=0)
    return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint', required=True)
    parser.add_argument('--output', type=Path, default=Path('artifacts/ime-engine-prototype'))
    parser.add_argument('--text', default='四叶草精致耳扣，小众轻奢。林')
    args = parser.parse_args()
    result = run(args.endpoint, args.output, args.text)
    print(json.dumps({'matched': result['text'] == result['actual'], 'segments': len(result['plan'])}))
