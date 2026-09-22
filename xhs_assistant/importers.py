"""Read-only Feishu OOXML/attachment importer. No workbook formulas are evaluated."""
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from zipfile import ZipFile
import hashlib
import json
import re
import unicodedata
import xml.etree.ElementTree as ET

IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
MAX_BYTES = 2 * 1024**3

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def zip_entries(archive):
    entries = archive.infolist()
    if len(entries) > 20000 or sum(i.file_size for i in entries) > MAX_BYTES:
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
        if info.file_size > 200 * 1024**2:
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


def preview_notes(workbook, attachments):
    index = image_index(attachments)
    candidates = []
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
            names = [n.strip() for n in re.split(r'[,，\n]',value('笔记图片').replace('\\n','\n')) if n.strip()]
            if not names: item.warnings.append('缺附件名称')
            for filename in names:
                matches = index.get(unicodedata.normalize('NFC',filename).casefold(),[])
                if len(matches) != 1:
                    item.warnings.append(('缺附件：' if not matches else '重名附件：')+filename)
                    continue
                image = matches[0]
                image.digest = hashlib.sha256(image.read()).hexdigest()
                item.images.append(image)
            if not item.external_id.strip():
                item.warnings.append('缺笔记ID，按来源链接或内容识别重复')
            key = item.external_id.strip() or item.link.strip()
            if not key: key = 'content:'+hashlib.sha256((item.title+'\0'+item.body).encode()).hexdigest()
            item.source_key = key
            payload = [item.title,item.body,item.topics,item.link,[i.digest for i in item.images],item.warnings]
            item.fingerprint = hashlib.sha256(json.dumps(payload,ensure_ascii=False).encode()).hexdigest()
            candidates.append(item)
    if not found: raise ValueError('没有找到包含“笔记标题”和“笔记内容/笔记正文”的工作表。')
    if not candidates: raise ValueError('表格中没有笔记记录。')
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
