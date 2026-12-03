"""Read-only Feishu OOXML/attachment importer. No workbook formulas are evaluated."""
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
import os
from pathlib import Path, PurePosixPath
from time import monotonic
from urllib.parse import urlsplit
from zipfile import ZipFile
import hashlib
import json
import re
import unicodedata
import xml.etree.ElementTree as ET

import requests

IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
MAX_BYTES = 2 * 1024**3
MAX_REFERENCE_BYTES = 32 * 1024**2
NOTE_IMAGE_ORDER_WARNING = '附件名与表格不一致，无法通过原图链接核验顺序。请核对图片顺序后再勾选。'

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def zip_entries(archive, *, limit_import_size=True):
    entries = archive.infolist()
    if limit_import_size and (len(entries) > 20000 or sum(i.file_size for i in entries) > MAX_BYTES):
        raise ValueError('压缩包过大：最多 20000 个文件、解压后 2GB。请分批导入。')
    seen = set()
    for info in entries:
        name = info.filename.replace('\\', '/')
        parts = PurePosixPath(name).parts
        if not parts or name.startswith('/') or '..' in parts or any(':' in p for p in parts):
            raise ValueError('压缩包含越界路径，已拒绝读取。')
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError('压缩包含符号链接，已拒绝读取。')
        key = unicodedata.normalize('NFC', name).casefold()
        if key in seen: raise ValueError('压缩包存在重名条目。')
        seen.add(key)
        if limit_import_size and info.file_size > 200 * 1024**2:
            raise ValueError('压缩包单文件超过 200MB。')
    return entries

@dataclass
class ImageInput:
    location: str
    member: str = ''
    digest: str = ''

    @property
    def name(self): return PurePosixPath(self.member.replace('\\','/')).name if self.member else Path(self.location).name

    def read(self):
        if self.member:
            with ZipFile(self.location) as z: return z.read(self.member)
        p = Path(self.location)
        if p.stat().st_size > 200 * 1024**2: raise ValueError('图片超过 200MB。')
        return p.read_bytes()

@dataclass
class Candidate:
    kind: str
    external_id: str
    title: str = ''
    body: str = ''
    topics: str = ''
    link: str = ''
    images: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    source: str = ''
    source_key: str = ''
    fingerprint: str = ''
    status: str = '新增'
    selected: bool = True
    image_match: str = ''
    sampling: dict = field(default_factory=dict)
    existing_note_id: str = ''
    existing_fingerprints: set = field(default_factory=set)
    existing_sampling: dict = field(default_factory=dict)
    previously_excluded: bool = False
    excluded_reason: str = ''
    record_exclusion: bool = False


def note_fingerprint(title, body, topics, link, images, warnings):
    digests = []
    for image in images:
        digest = image.digest
        if not digest:
            digest = hashlib.sha256(image.read()).hexdigest()
            image.digest = digest
        digests.append(digest)
    payload = [title, body, topics, link, digests, list(warnings)]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


def image_index(path):
    path = Path(path)
    result = {}
    if path.is_dir():
        candidates = []
        for p in path.rglob('*'):
            if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES:
                if not p.resolve().is_relative_to(path.resolve()) or p.is_symlink():
                    raise ValueError('附件目录包含外部链接。')
                candidates.append(ImageInput(str(p)))
    else:
        with ZipFile(path) as z:
            candidates = [ImageInput(str(path), i.filename) for i in zip_entries(z)
                          if not i.is_dir() and Path(i.filename).suffix.lower() in IMAGE_SUFFIXES]
    for item in candidates:
        result.setdefault(unicodedata.normalize('NFC',item.name).casefold(), []).append(item)
    return result


def worksheets(path):
    with ZipFile(path) as z:
        zip_entries(z)
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [''.join(t.text or '' for t in n.findall('.//s:t',NS)) for n in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        workbook = ET.fromstring(z.read('xl/workbook.xml'))
        relations = {n.get('Id'):n.get('Target') for n in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        for sheet in workbook.findall('s:sheets/s:sheet',NS):
            target = relations[sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
            name = target.lstrip('/') if target.startswith('/') else 'xl/' + target
            if '..' in PurePosixPath(name).parts: raise ValueError('工作表路径异常。')
            rows = []
            for row in ET.fromstring(z.read(name)).findall('s:sheetData/s:row',NS):
                values = {}
                for c in row:
                    ref = c.get('r',''); column = re.sub(r'\d','',ref)
                    if c.find('s:f',NS) is not None:
                        raise ValueError('导入表含公式，请先在表格中转为值后导入。')
                    v = c.find('s:v',NS)
                    value = v.text or '' if v is not None else ''
                    if c.get('t') == 's': value = strings[int(value)]
                    elif c.get('t') == 'inlineStr': value = ''.join(t.text or '' for t in c.findall('.//s:t',NS))
                    values[column] = value
                rows.append(values)
            yield sheet.get('name',''), rows


def note_image_urls(value):
    urls = re.split(r'[,，\s]+', value.replace('\\n', '\n').strip())
    for url in urls:
        try:
            host = urlsplit(url)
        except ValueError:
            return []
        if (host.scheme != 'https' or
                not re.fullmatch(r'[a-z0-9-]+\.xhscdn\.com', host.netloc, re.I) or
                not host.path.strip('/')):
            return []
    return urls


def note_image_digest(url):
    if os.environ.get('XHS_OFFLINE_SERVICES') == '1' or note_image_urls(url) != [url]:
        return None
    digest = hashlib.sha256()
    size = 0
    deadline = monotonic() + 12
    try:
        with requests.get(url, stream=True, timeout=(3, 5), allow_redirects=False,
                          headers={'Referer': 'https://www.xiaohongshu.com/'}) as response:
            if response.status_code != 200:
                return None
            for block in response.iter_content(65536):
                size += len(block)
                if size > MAX_REFERENCE_BYTES or monotonic() > deadline:
                    return None
                digest.update(block)
    except requests.RequestException:
        return None
    return digest.hexdigest() if size else None


def _ordered_note_images(images, digests):
    by_digest = defaultdict(deque)
    for image in images:
        by_digest[image.digest].append(image)
    ordered = []
    for digest in digests:
        matches = by_digest.get(digest)
        if not matches:
            return None
        ordered.append(matches.popleft())
    return ordered


def preview_notes(workbook, attachments):
    with ThreadPoolExecutor(max_workers=8) as pool:
        return _preview_notes(workbook, attachments, pool)


def _preview_notes(workbook, attachments, pool):
    index = image_index(attachments)
    candidates = []
    pending_order = []
    downloads = {}
    found = False
    for sheet, rows in worksheets(workbook):
        headers = None
        for row in rows:
            if headers is None:
                mapped = {v.strip():k for k,v in row.items()}
                if '笔记标题' in mapped and ('笔记内容' in mapped or '笔记正文' in mapped):
                    headers = mapped; found = True
                continue
            def value(*names):
                return next((row.get(headers[n],'') for n in names if n in headers), '')
            if not any(row.values()): continue
            item = Candidate('note',value('笔记ID'),value('笔记标题'),value('笔记内容','笔记正文'),
                             value('笔记话题'),value('笔记链接'),source=str(Path(workbook).resolve())+'#'+sheet)
            if not item.title.strip(): item.warnings.append('缺标题')
            if not item.body.strip(): item.warnings.append('缺正文')
            attachment_text=value('附件名称','笔记图片').replace('\\n','\n')
            separated=re.sub(r'(\.(?:jpg|jpeg|png|webp|bmp))\s*[,，\n]+\s*',lambda m:m[1]+'\x00',attachment_text,flags=re.I)
            names=[n.strip() for n in separated.split('\x00') if n.strip()]
            if not names: item.warnings.append('缺附件名称')
            exact = [index.get(unicodedata.normalize('NFC',name).casefold(),[]) for name in names]
            if names and all(len(matches)==1 for matches in exact):
                item.images = [matches[0] for matches in exact]
                item.image_match = '按附件名称匹配，顺序与表格一致'
            elif names and not any(exact) and item.external_id.strip():
                pattern=re.compile(re.escape(item.external_id.strip())+r'(?:\((\d+)\))?\.[^.]+$',re.I)
                numbered=[]
                for matches in index.values():
                    for image in matches:
                        match=pattern.fullmatch(image.name)
                        if match:numbered.append((int(match[1]) if match[1] else 0,image))
                numbered.sort(key=lambda pair:pair[0])
                if len(numbered)==len(names) and [n for n,_ in numbered]==list(range(len(names))):
                    item.images=[image for _,image in numbered]
                    item.image_match='按笔记 ID 匹配附件'
                    if len(item.images) > 1:
                        urls = note_image_urls(value('笔记图片链接'))
                        futures = []
                        if len(urls) == len(item.images):
                            for url in urls:
                                if url not in downloads:
                                    downloads[url] = pool.submit(note_image_digest, url)
                                futures.append(downloads[url])
                        pending_order.append((item, futures))
                else:
                    item.warnings.append(f'附件名未匹配；按笔记 ID 找到 {len(numbered)} 张，表格列出 {len(names)} 张，数量或编号不一致，请核对')
                    item.selected=False
            else:
                for filename,matches in zip(names,exact):
                    if len(matches)!=1:
                        item.warnings.append(('缺附件：' if not matches else '重名附件：')+filename)
                        item.selected=False
                    else:item.images.append(matches[0])
                if not names:item.selected=False
            for image in item.images:
                image.digest=hashlib.sha256(image.read()).hexdigest()
            if not item.external_id.strip():
                item.warnings.append('缺笔记ID，按来源链接或内容识别重复')
            key = item.external_id.strip() or item.link.strip()
            if not key: key = 'content:'+hashlib.sha256((item.title+'\0'+item.body).encode()).hexdigest()
            item.source_key = key
            candidates.append(item)
    if not found: raise ValueError('没有找到包含“笔记标题”和“笔记内容/笔记正文”的工作表。')
    if not candidates: raise ValueError('表格中没有笔记记录。')
    done, unfinished = wait(downloads.values(), timeout=45)
    for future in unfinished:
        future.cancel()
    for item, futures in pending_order:
        ordered = None
        if futures and all(future in done for future in futures):
            ordered = _ordered_note_images(item.images, [future.result() for future in futures])
        if ordered is not None:
            item.images = ordered
            item.image_match = '按笔记图片链接核验原图顺序'
        else:
            item.image_match = '按文件名编号暂排，原图顺序待核对'
            item.warnings.append(NOTE_IMAGE_ORDER_WARNING)
            item.selected = False
    for item in candidates:
        item.fingerprint = note_fingerprint(item.title, item.body, item.topics, item.link, item.images, item.warnings)
    return candidates


def preview_products(directory):
    root = Path(directory)
    folders = sorted([p for p in root.iterdir() if p.is_dir()],key=lambda p:p.name)
    if any(p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES for p in root.iterdir()): folders.insert(0,root)
    result = []
    for folder in folders:
        item = Candidate('product',folder.name,source=str(folder.resolve()))
        if not re.fullmatch(r'[A-Za-z0-9_-]+', folder.name):
            item.warnings.append('目录名不像商品ID，请核对并修改'); item.selected = False
        for image in sorted(folder.iterdir(),key=lambda p:[int(x) if x.isdigit() else x.casefold() for x in re.split(r'(\d+)',p.name)]):
            if image.is_file() and image.suffix.lower() in IMAGE_SUFFIXES:
                if image.is_symlink() or not image.resolve().is_relative_to(root.resolve()): raise ValueError('商品目录含外部链接。')
                item.images.append(ImageInput(str(image),digest=sha(image)))
        if not item.images: item.warnings.append('无图片，可稍后补充')
        result.append(item)
    if not result: raise ValueError('未找到商品ID文件夹或图片。')
    return result


def preview_product_workbook(workbook):
    """Read product export IDs as text without evaluating formulas or fetching images."""
    result=[];found=False
    for sheet,rows in worksheets(workbook):
        headers=None
        for row in rows:
            if headers is None:
                mapped={v.strip().replace(' ','').casefold():k for k,v in row.items()}
                identity=next((mapped[n] for n in ('itemid','商品id') if n in mapped),None)
                title=next((mapped[n] for n in ('商品标题','商品名称') if n in mapped),None)
                if identity and title:headers=(identity,title);found=True
                continue
            if not any(v.strip() for v in row.values()):continue
            key=row.get(headers[0],'').strip();name=row.get(headers[1],'').strip()
            item=Candidate('product',key,name,source=str(Path(workbook).resolve())+'#'+sheet)
            if not key or not re.fullmatch(r'[A-Za-z0-9_-]+',key):
                item.warnings.append('商品 ID 缺失或格式异常，请核对');item.selected=False
            if not name:item.warnings.append('缺商品名称，可在预览中补充')
            result.append(item)
    if not found:raise ValueError('未找到商品表头：需要 itemId/商品ID 和 商品标题/商品名称。')
    if not result:raise ValueError('表格中没有商品记录。')
    return result
