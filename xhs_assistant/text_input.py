"""Clipboard and browser key input; no IME or editor-internal commands.

Title/body follow the observed VL clipboard path. Topics use character keys;
product search uses Chromium text insertion, as DrissionPage Element.input does.
The clipboard is overwritten, like a normal copy action; never silently restore
an old value over a user's later clipboard change.
"""
from contextlib import nullcontext
import unicodedata

from .browser_fill import FillError
from .windows_clipboard import WindowsClipboard, dependency_ready


def clipboard_for(page):
    return WindowsClipboard()


def validate_text(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    if any(unicodedata.category(c) == 'Cc' and c != '\n' for c in text):
        raise FillError('文案含不支持的控制字符，请先删除制表符等控制字符。')
    return text


# Read-only signature. Ranges are detached copies; no selection/DOM is modified.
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


class TextWriter:
    def __init__(self, page, checkpoint, clipboard=None):
        self.page, self.checkpoint = page, checkpoint
        self.clipboard = clipboard if clipboard is not None else clipboard_for(page)
        self.cdp = None

    def close(self):
        if self.cdp is not None:
            self.cdp.detach()
            self.cdp = None

    def _capture(self, field):
        field.evaluate('()=>new Promise(requestAnimationFrame)')
        state = field.evaluate(SIGNATURE)
        if not state['focused']:
            raise FillError('输入焦点已变化，已停止填写。')
        return state

    def _guard(self, field, stage, url, state):
        self.checkpoint(stage)
        if self.page.url != url or field.evaluate(SIGNATURE) != state or not state['focused']:
            raise FillError('输入焦点、光标或页面文案已变化，已停止；请检查浏览器内容。')

    def _prepare(self, field, stage, position_end):
        self.checkpoint(stage)
        url = self.page.url
        before = field.evaluate(SIGNATURE)
        if not field.evaluate('el=>document.hasFocus()&&document.activeElement===el'):
            from .integrations.pointer import move_click
            move_click(self.page, field, lambda: self.checkpoint(stage))
        state = self._capture(field)
        if (state['content'], state['topics']) != (before['content'], before['topics']):
            raise FillError('定位输入框期间页面内容已变化，已停止；未覆盖。')
        self._guard(field, stage, url, state)
        if position_end:
            self.page.keyboard.press('Control+End')
            updated = self._capture(field)
            if (updated['content'], updated['topics']) != (state['content'], state['topics']):
                raise FillError('移动光标期间文案已变化，已停止填写。')
            at_end = field.evaluate('''el=>{
              if(el.tagName==='INPUT'||el.tagName==='TEXTAREA')
                return el.selectionStart===el.value.length&&el.selectionEnd===el.value.length;
              const s=getSelection();if(!s.rangeCount||!s.isCollapsed||!el.contains(s.anchorNode))return false;
              const r=s.getRangeAt(0).cloneRange();r.setEnd(el,el.childNodes.length);
              return !r.toString().trim()&&!r.cloneContents().querySelector('a.tiptap-topic');
            }''')
            if not at_end:
                raise FillError('未能将光标移到正文末尾，已停止；未使用脚本修改光标。')
            state = updated
        return url, state

    def press(self, field, key, stage, *, position_end=False):
        url, state = self._prepare(field, stage, position_end)
        self._guard(field, stage, url, state)
        self.page.keyboard.press(key)
        return self._capture(field)

    def write(self, field, text, stage, *, position_end=False, replace=False, mode='paste', require_empty=False):
        text = validate_text(text)
        if mode not in ('paste', 'keys', 'insert'):
            raise ValueError('Unsupported text input mode')
        url, state = self._prepare(field, stage, position_end)
        if require_empty and (state['content'].strip() or state['topics']):
            raise FillError('输入框已有内容，已停止；未覆盖。')
        if not text:
            return state
        # VL uses character input for a one-character title/body as well.
        if mode == 'paste' and len(text) == 1:
            mode = 'keys'
        lease = self.clipboard.lease() if mode == 'paste' else nullcontext()
        with lease:
            token = None
            if mode == 'paste':
                self._guard(field, stage, url, state)
                try:
                    token = self.clipboard.write(text)
                except Exception as exc:
                    raise FillError('无法写入剪贴板，已停止；未改用其他输入方式。') from exc
                self._guard(field, stage, url, state)
            if replace:
                self._guard(field, stage, url, state)
                self.page.keyboard.press('Control+a')
                updated = self._capture(field)
                if (updated['content'], updated['topics']) != (state['content'], state['topics']):
                    raise FillError('选择文字期间页面内容已变化，已停止填写。')
                selected_all = field.evaluate('''el=>{
                  if(el.tagName==='INPUT'||el.tagName==='TEXTAREA')
                    return el.selectionStart===0&&el.selectionEnd===el.value.length;
                  const s=getSelection();if(!s.rangeCount)return false;
                  const r=s.getRangeAt(0);
                  if(!el.contains(r.startContainer)||!el.contains(r.endContainer))return false;
                  const before=r.cloneRange(),after=r.cloneRange();
                  before.selectNodeContents(el);before.setEnd(r.startContainer,r.startOffset);
                  after.selectNodeContents(el);after.setStart(r.endContainer,r.endOffset);
                  return !before.toString()&&!after.toString()&&
                    !before.cloneContents().querySelector('a.tiptap-topic')&&
                    !after.cloneContents().querySelector('a.tiptap-topic');
                }''')
                if not selected_all:
                    raise FillError('输入框没有完整选中文字，已停止；未删除或粘贴。')
                state = updated
            self._guard(field, stage, url, state)
            if mode == 'paste':
                if not self.clipboard.matches(token):
                    raise FillError('剪贴板内容已变化，已停止；没有粘贴或自动重试。')
                self.page.keyboard.press('Control+v')
                state = self._capture(field)
            elif mode == 'insert':
                if replace:
                    self.page.keyboard.press('Delete')
                    state = self._capture(field)
                    self._guard(field, stage, url, state)
                self.page.keyboard.insert_text(text)
                state = self._capture(field)
            else:
                for char in text:
                    self._guard(field, stage, url, state)
                    if char == '\n':
                        self.page.keyboard.press('Enter')
                    elif char.isascii():
                        self.page.keyboard.type(char)
                    else:
                        if self.cdp is None:
                            self.cdp = self.page.context.new_cdp_session(self.page)
                        self.cdp.send('Input.dispatchKeyEvent', {'type': 'char', 'text': char})
                    state = self._capture(field)
            self._guard(field, stage, url, state)
            return state
