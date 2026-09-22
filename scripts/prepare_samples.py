"""Copy user-provided samples without modifying originals. Keep private material out of Git."""
import argparse
import hashlib
import json
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.storage import write_json

def digest(path):
    with path.open('rb') as stream: return hashlib.file_digest(stream,'sha256').hexdigest()

parser=argparse.ArgumentParser()
parser.add_argument('--source',type=Path,required=True)
parser.add_argument('--target',type=Path,default=Path('samples/private'))
args=parser.parse_args()
source=args.source.resolve(); target=args.target.resolve()
if target==source or source in target.parents or target in source.parents:
    parser.error('样本目标必须独立于来源目录')
entries=[]
for group in ('飞书','GPT'):
    directory=source/group
    if not directory.is_dir(): parser.error('缺少样本目录：'+group)
    for file in sorted(directory.rglob('*')):
        if file.is_symlink(): raise ValueError('不复制链接')
        if not file.is_file(): continue
        relative=file.relative_to(source); dest=target/relative
        before=digest(file)
        dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists():
            if digest(dest)!=before: raise ValueError('目标已有不同内容，拒绝覆盖：'+str(dest))
        else: shutil.copy2(file,dest)
        assert digest(dest)==before and digest(file)==before
        entries.append({'relative_path':str(relative),'size':dest.stat().st_size,'sha256':before})
ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
workbook=next((target/'飞书').glob('*.xlsx'))
with ZipFile(workbook) as archive:
    sheet=ET.fromstring(archive.read('xl/worksheets/sheet2.xml'))
    rows=sheet.findall('s:sheetData/s:row',ns)
    # Sample inventory, not the future general-purpose workbook importer.
    notes=len(rows)-1
attachments=sum(1 for p in (target/'飞书').rglob('*') if p.is_file() and p.suffix.lower() in ('.jpg','.png','.webp','.jpeg'))
gpt_groups=[d for d in (target/'GPT').iterdir() if d.is_dir()]
report={'files':entries,'file_count':len(entries),'reference_notes':notes,'reference_images':attachments,
        'gpt_groups':len(gpt_groups),'gpt_images':sum(1 for d in gpt_groups for p in d.iterdir() if p.is_file()),
        'copies_verified_sha256':True,'source_unchanged':True}
write_json(target/'manifest.json',report)
print(json.dumps({k:v for k,v in report.items() if k!='files'},ensure_ascii=False))
