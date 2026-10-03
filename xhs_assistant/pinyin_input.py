"""Offline dictionary composition input. Automation, not Windows IME/human input."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import hashlib
import unicodedata
import time

from PySide6.QtCore import QTextBoundaryFinder
from .browser_fill import FillError

DICTIONARY = Path(__file__).parent / 'assets/pinyin/dictionary.txt'
DICTIONARY_SHA256 = '408700f28a56091fa07f3b849a0f134fbfc71e6b2ae9b3f52973a5b076f599ff'


def graphemes(text):
    finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, text)
    data = text.encode('utf-16-le'); start = 0
    while (end := finder.toNextBoundary()) >= 0:
        yield data[start * 2:end * 2].decode('utf-16-le')
        start = end


def han(text):
    return any(unicodedata.name(c, '').startswith(('CJK UNIFIED IDEOGRAPH', 'CJK COMPATIBILITY IDEOGRAPH'))
               or c == '〇' for c in text)


@dataclass(frozen=True)
class Segment:
    text: str
    pinyin: str = ''


class DictionaryIME:
    def __init__(self):
        try:
            data = DICTIONARY.read_bytes()
            if hashlib.sha256(data).hexdigest() != DICTIONARY_SHA256:
                raise ValueError('dictionary checksum')
            self.by_code = defaultdict(list); self.by_word = defaultdict(list)
            for line in data.decode('utf-16').splitlines():
                word, frequency, flag, *syllables = line.split()
                code = ''.join(syllables).lower(); weight = float(frequency)
                self.by_code[code].append((weight, word))
                self.by_word[word].append((weight, code))
            for entries in self.by_code.values(): entries.sort(reverse=True)
            self.max_length = max(map(len, self.by_word))
        except (OSError, ValueError) as exc:
            raise FillError('拼音词库缺失或损坏，请重新解压完整程序包。') from exc

    def candidates(self, code):
        return list(dict.fromkeys(word for _, word in self.by_code.get(code, [])))

    def choose(self, code, expected):
        for candidate in self.candidates(code):
            if candidate == expected: return candidate
        raise FillError(f'拼音“{code}”没有对应候选“{expected}”，已停止，未直接补字。')

    def plan(self, text):
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        clusters = list(graphemes(text)); result = []; pos = 0
        while pos < len(clusters):
            cluster = clusters[pos]
            if not han(cluster):
                if any(unicodedata.category(c) == 'Cc' and c != '\n' for c in cluster):
                    raise FillError('文案含不支持的控制字符，请先删除制表符等控制字符。')
                result.append(Segment(cluster)); pos += 1; continue
            for length in range(min(self.max_length, len(clusters) - pos), 0, -1):
                word = ''.join(clusters[pos:pos + length])
                if word in self.by_word:
                    code = max(self.by_word[word])[1]
                    result.append(Segment(self.choose(code, word), code))
                    pos += length; break
            else:
                raise FillError(f'拼音词库暂不支持“{cluster}”，请先调整文案；未开始上传填写。')
        return result


@lru_cache(maxsize=1)
def dictionary():
    return DictionaryIME()


# Compare semantic text and logical caret offsets, not temporary editor decorations.
SIGNATURE = '''el=>{
 const s=getSelection();
 const read=n=>{
   if(n.nodeType===3)return n.textContent;
   if(n.nodeName==='BR')return n.classList.contains('ProseMirror-trailingBreak')?'':'\\n';
   if(n.nodeType===1&&n.matches('.ProseMirror-separator'))return '';
   let text='';for(const c of n.childNodes)text+=read(c);
   return text+(['P','DIV'].includes(n.nodeName)?'\\n':'');
 };
 const offset=(node,pos)=>{if(!node||!(node===el||el.contains(node)))return null;
   const r=document.createRange();r.selectNodeContents(el);r.setEnd(node,pos);
   return read(r.cloneContents());};
 const input=el.tagName==='INPUT'||el.tagName==='TEXTAREA';
 return {focused:document.hasFocus()&&document.activeElement===el,
   content:input?el.value:read(el),
   topics:input?[]:Array.from(el.querySelectorAll('a.tiptap-topic')).map(a=>a.dataset.topic),
   selection:input?[el.selectionStart,el.selectionEnd]:[offset(s.anchorNode,s.anchorOffset),offset(s.focusNode,s.focusOffset)]};
}'''


class CompositionWriter:
    def __init__(self, page, checkpoint, delay_ms=45):
        self.page = page; self.checkpoint = checkpoint; self.delay_ms = delay_ms
        self.engine = dictionary()
        self.cdp = page.context.new_cdp_session(page)

    def close(self):
        self.cdp.detach()

    def write(self, field, text, stage, *, position_end=False):
        plan = self.engine.plan(text)
        url = self.page.url
        from .integrations.pointer import move_click
        if not field.evaluate('el=>document.hasFocus()&&document.activeElement===el'):
            move_click(self.page, field, lambda: self.checkpoint(stage))
        if position_end:
            field.press('Control+End')
            field.evaluate('()=>new Promise(requestAnimationFrame)')
        expected = field.evaluate(SIGNATURE)
        active = False

        def same():
            return self.page.url == url and field.evaluate(SIGNATURE) == expected and expected['focused']

        def guard():
            self.checkpoint(stage)
            if not same(): raise FillError('输入焦点、光标或页面文案已变化，已停止；请检查浏览器内容。')

        def capture():
            nonlocal expected
            # Let editor transactions finish before taking the next ownership snapshot.
            field.evaluate('()=>new Promise(requestAnimationFrame)')
            expected = field.evaluate(SIGNATURE)
            if not expected['focused']: raise FillError('输入焦点已变化，已停止填写。')

        try:
            for item in plan:
                rate=getattr(self,'chars_per_minute',None)
                step_ms=(60000*len(list(graphemes(item.text)))/rate/(len(item.pinyin)+1)) if rate else self.delay_ms
                started=time.monotonic()
                def pause():
                    if not rate:
                        self.page.wait_for_timeout(step_ms);return
                    deadline=started+step_ms/1000
                    while (remaining:=deadline-time.monotonic())>0:
                        guard()
                        self.page.wait_for_timeout(min(remaining*1000,100))
                guard()
                if item.pinyin:
                    for length in range(1, len(item.pinyin) + 1):
                        started=time.monotonic()
                        guard()
                        self.cdp.send('Input.imeSetComposition', dict(text=item.pinyin[:length],
                                      selectionStart=length, selectionEnd=length))
                        active = True; capture()
                        pause()
                    started=time.monotonic()
                    guard()
                    self.cdp.send('Input.insertText', {'text': self.engine.choose(item.pinyin, item.text)})
                    active = False
                elif item.text == '\n':
                    # Use the editor's normal paragraph transaction. Its topic plugin
                    # intercepts Enter, Shift+Enter and even CDP newline as candidate selection.
                    result = field.evaluate('''el=>{
                        if(!el.isContentEditable)return 'plain';
                        if(el.editor?.commands?.splitBlock)return el.editor.commands.splitBlock()?'done':'failed';
                        return 'generic';}''')
                    if result == 'failed': raise FillError('编辑器未接受换行，已停止填写。')
                    if result == 'plain': self.cdp.send('Input.insertText', {'text': '\n'})
                    elif result == 'generic': field.press('Shift+Enter')
                else:
                    # A whole grapheme: ZWJ emoji, skin tones, flags, combining marks stay intact.
                    self.cdp.send('Input.insertText', {'text': item.text})
                capture()
                pause()
            guard()
            return expected
        except Exception:
            # Cancel only the composition we still own. Never refocus another field to clean up.
            if active:
                try:
                    if same(): self.cdp.send('Input.imeSetComposition', dict(text='', selectionStart=0, selectionEnd=0))
                except Exception: pass
            raise
