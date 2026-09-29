"""One selection per note; bounded, interruptible completion and content checks."""
import hashlib
import time
from pathlib import Path
from tempfile import mkdtemp, gettempdir
import shutil
from uuid import uuid4

from ..browser_fill import FillError

IMAGE_INPUT = 'input[type=file][multiple][accept=".jpg,.jpeg,.png,.webp"]'
PREVIEWS = '.img-container img.img.preview'
MAX_IMAGES = 18
MAX_IMAGE_BYTES = 32 * 1024 * 1024


class ImageUpload:
    def __init__(self, page, guard):
        self.page = page
        self.guard = guard

    def state(self):
        return self.page.evaluate(r'''selector => {
            const images = Array.from(document.querySelectorAll(selector));
            const containers = Array.from(document.querySelectorAll('.img-container'));
            return {
                sources: images.map(e => e.src),
                containers: containers.length,
                ready: images.filter(e => {
                    const edit = e.closest('.img-container').querySelector('.edit-btn');
                    return e.complete && e.naturalWidth > 0 && edit && !edit.disabled;
                }).length,
                failed: containers.some(e => /上传失败|上传出错|上传异常|重新上传/.test(e.innerText))
            };
        }''', PREVIEWS)

    def hashes(self, sources, deadline, checkpoint, expected=None):
        # Start the async work without blocking Python on an unbounded fetch.
        # Only this readback job is aborted/removed; platform uploads are untouched.
        key = '__xhsImageHash_' + uuid4().hex
        self.page.evaluate('''({key, sources, expected}) => {
            const job = {controller: new AbortController(), done: false};
            window[key] = job;
            (async () => {
                try {
                    job.hashes = []; job.contents = [];
                    for (const source of sources) {
                        if (job.controller.signal.aborted) return;
                        const response = await fetch(source, {signal: job.controller.signal});
                        if (!response.ok) throw new Error('image unavailable');
                        const buffer = await response.arrayBuffer();
                        if (buffer.byteLength > 32 * 1024 * 1024) throw new Error('preview too large');
                        const hash = await crypto.subtle.digest('SHA-256', buffer);
                        const hex = Array.from(new Uint8Array(hash)).map(v => v.toString(16).padStart(2, '0')).join('');
                        let content = null;
                        if (expected && hex !== expected[job.hashes.length]) {
                            const bytes = new Uint8Array(buffer); let binary = '';
                            for (let i=0; i<bytes.length; i+=32768) binary += String.fromCharCode(...bytes.subarray(i,i+32768));
                            content = btoa(binary);
                        }
                        job.hashes.push(hex); job.contents.push(content);
                    }
                } catch (_) {job.failed = true;}
                finally {job.done = true;}
            })();
        }''', {'key': key, 'sources': sources, 'expected': expected})
        try:
            while True:
                checkpoint()
                if time.monotonic() >= deadline:
                    raise FillError('图片内容核对超时，请检查浏览器；已保留页面，未自动重传。')
                result = self.page.evaluate('''key => {
                    const job = window[key];
                    return job ? {done: job.done, failed: job.failed, hashes: job.done ? job.hashes : null, contents: job.done ? job.contents : null} : null;
                }''', key)
                if not result or result.get('failed'):
                    raise FillError('无法读取图片内容，请检查浏览器；已保留页面，未自动重传。')
                if result['done']:
                    if self.state()['sources'] != sources:
                        raise FillError('核对期间页面图片内容或顺序已变化，请检查浏览器。')
                    return (result['hashes'], result['contents']) if expected is not None else result['hashes']
                self.page.wait_for_timeout(200)
        finally:
            try:
                self.page.evaluate('''key => {
                    if (window[key]) {window[key].controller.abort(); delete window[key];}
                }''', key)
            except Exception:
                pass  # A closed/navigated document has already discarded the job.

    def matches(self, files, deadline, checkpoint):
        import base64
        sources = self.state()['sources']
        if len(sources) != len(files): return False
        expected = [hashlib.sha256(f['buffer']).hexdigest() for f in files]
        hashes, contents = self.hashes(sources, deadline, checkpoint, expected)
        for index, (actual, wanted) in enumerate(zip(hashes, expected)):
            if actual == wanted: continue
            checkpoint()
            if not contents[index] or not identical_pixels(files[index]['buffer'], base64.b64decode(contents[index])):
                return False
        return self.state()['sources'] == sources

    def upload(self, files, *, timeout=None, quiet=.6):
        # Buffer lists have a 50 MiB aggregate limit in Playwright. Production
        # uses the checked, persistent asset paths. Buffer-only callers need
        # private snapshots retained for the lifetime of the browser document.
        temp_root = Path(gettempdir()).resolve()
        staging = None
        if any(not file.get('source_path') for file in files):
            staging = Path(mkdtemp(prefix='xhs-upload-', dir=temp_root)).resolve()
            if staging.parent != temp_root: raise FillError('无法创建隔离上传副本，未上传。')
        self.submission_started = False
        try:
            self._upload(files, staging, timeout=timeout, quiet=quiet)
        finally:
            if staging is not None:
                # A browser File/blob can still read the native file after this
                # method returns. Never remove it while its document is open.
                def cleanup(*_):
                    if staging.parent == temp_root:
                        shutil.rmtree(staging, ignore_errors=True)
                if self.submission_started and not self.page.is_closed():
                    self.page.once('close', cleanup)
                else:
                    cleanup()

    def _upload(self, files, staging, *, timeout, quiet):
        if not files or len(files) > MAX_IMAGES:
            raise FillError('请提供 1 至 18 张图片。')
        expected = []
        paths = []
        for index, file in enumerate(files, 1):
            self.guard(f'校验整组图片 {index}/{len(files)}')
            content = file['buffer']
            if not content or len(content) > MAX_IMAGE_BYTES:
                raise FillError(f'第 {index} 张图片为空或超过 32MB，未上传。')
            expected.append(hashlib.sha256(content).hexdigest())
            # Separate numbered directories also handle identical input names.
            # Only a basename is used; caller paths can never escape staging.
            suffix = Path(file['name']).suffix.lower()
            if suffix not in ('.jpg', '.jpeg', '.png', '.webp'):
                raise FillError(f'第 {index} 张图片格式不支持，未上传。')
            try:
                if file.get('source_path'):
                    path = Path(file['source_path']).resolve(strict=True)
                    if hashlib.sha256(path.read_bytes()).hexdigest() != expected[-1]:
                        raise FillError(f'第 {index} 张素材内容已变化，未上传。')
                else:
                    folder = staging / str(index)
                    folder.mkdir()
                    path = folder / Path(file['name']).name
                    path.write_bytes(content)
            except OSError as exc:
                raise FillError(f'第 {index} 张上传文件无法准备，请检查素材或临时目录空间；未上传。') from exc
            paths.append(str(path))
        self.guard(f'提交整组图片，共 {len(files)} 张')
        state = self.state()
        if state['containers'] or state['sources']:
            raise FillError('页面图片数量已变化，停止上传以免覆盖或错序。')
        has_content = self.page.evaluate('''() => {
            const title = document.querySelector('input[placeholder="填写标题会有更多赞哦"]');
            const body = document.querySelector('.tiptap[contenteditable=true]');
            return Boolean(title?.value || body?.innerText.trim() ||
                document.querySelector('.draggable-good-card-container') ||
                Array.from(document.querySelectorAll('input[type=file]')).some(e => e.files.length));
        }''')
        if has_content:
            raise FillError('页面已有未提交内容，未覆盖，请先在浏览器处理。')
        control = self.page.locator(IMAGE_INPUT)
        if control.count() != 1 or control.is_disabled():
            raise FillError('页面整组上传控件不可用，未上传，请检查页面。')
        # Budget includes submission, platform processing, settling and readback.
        # Large groups get up to 15 minutes, with a 3-minute minimum.
        budget = timeout if timeout is not None else min(900, 180 + sum(len(f['buffer']) for f in files) / 1024**2 * 2)
        deadline = time.monotonic() + budget
        try:
            self.submission_started = True
            control.set_input_files(paths, timeout=max(1, min(45000, budget * 1000)))
        except Exception as exc:
            from playwright.sync_api import TimeoutError as BrowserTimeout
            detail = str(exc)
            if 'not co-located with the server' in detail:
                raise FillError('浏览器连接未识别为同机，触发整组 50 MiB 传输限制；本次未提交图片，请检查连接配置。') from exc
            if 'Cannot set buffer larger than 50Mb' in detail:
                raise FillError('整组图片超过内存提交的 50 MiB 限制；本次未提交图片，请检查文件路径提交方式。') from exc
            if isinstance(exc, BrowserTimeout):
                raise FillError('整组图片提交超时，请检查浏览器；可能已有部分图片，未自动重传。') from exc
            if 'Target page, context or browser has been closed' in detail:
                raise FillError('提交图片时浏览器页面或连接已关闭，请检查浏览器；未自动重传。') from exc
            raise FillError('整组图片提交未完成，请检查浏览器；可能已有部分图片，未自动重传。') from exc
        stable_at = None
        previous = None
        progress = f'整组图片已就绪 0/{len(files)} 张'
        while True:
            self.guard(progress)
            state = self.state()
            count = len(state['sources'])
            progress = f'整组图片已就绪 {state["ready"]}/{len(files)} 张'
            if count > len(files) or state['containers'] > len(files):
                raise FillError('页面图片数量超过本组数量，请检查浏览器；未自动重传。')
            if state['failed']:
                raise FillError(f'页面提示图片上传失败（已就绪 {state["ready"]}/{len(files)}），请检查浏览器；未自动重传。')
            if time.monotonic() >= deadline:
                raise FillError(f'整组图片上传超时（预览 {count}/{len(files)}，已就绪 {state["ready"]}/{len(files)}），请检查浏览器；已保留页面，未自动重传。')
            if count == state['ready'] == state['containers'] == len(files):
                if state != previous:
                    stable_at = time.monotonic()
                if time.monotonic() - stable_at >= quiet:
                    break
            else:
                stable_at = None
            previous = state
            self.page.wait_for_timeout(200)
        if not self.matches(files, deadline, lambda: self.guard(f'核对整组图片内容和顺序，共 {len(files)} 张')):
            raise FillError('图片内容或顺序不一致，请在浏览器检查；已保留页面，未自动重传。')
        self.guard(f'整组图片核对完成，共 {len(files)} 张')
        if self.state() != state:
            raise FillError('核对后页面图片状态已变化，请在浏览器检查。')


def identical_pixels(original, preview):
    """Allow metadata-only changes; never accept perceptual/approximate similarity."""
    from io import BytesIO
    from PIL import Image, ImageOps
    try:
        with Image.open(BytesIO(original)) as left, Image.open(BytesIO(preview)) as right:
            if left.size != right.size or left.info.get('icc_profile', b'') != right.info.get('icc_profile', b''):
                return False
            if getattr(left, 'n_frames', 1) != 1 or getattr(right, 'n_frames', 1) != 1:
                return False
            a = ImageOps.exif_transpose(left).convert('RGBA')
            b = ImageOps.exif_transpose(right).convert('RGBA')
            return a.size == b.size and a.tobytes() == b.tobytes()
    except (OSError, ValueError, Image.DecompressionBombError):
        return False
