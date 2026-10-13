"""Refresh generated delivery documentation and checksums; no business data access."""
import hashlib
import json
import zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def main():
    report_path=ROOT/'artifacts/vl-migration/package-check.json'
    report=json.loads(report_path.read_text('utf-8'))
    directory=Path(report['exe']).parent;archive=Path(report['zip'])
    assert directory.is_relative_to(ROOT/'dist') and archive.is_relative_to(ROOT/'dist')
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==report['zip_sha256']
    retired=ROOT/'docs/vl-retired-files.json'
    manifest=json.loads(retired.read_text('utf-8'))
    manifest['deleted']=[p for p in manifest['deleted'] if not (ROOT/p).exists()]
    for name in ['tests/test_publish_tab_selection.py','tests/test_windows_clipboard.py']:
        if name not in manifest['deleted']:manifest['deleted'].append(name)
    retired.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),'utf-8')
    for name in ['发布功能大换代设计-VL核心移植-20261012.md','VL核心移植实施与验收-20261012.md',
                 'vl-source-manifest.json','vl-alignment-evidence.json','vl-retired-files.json']:
        (directory/'开发说明'/name).write_bytes((ROOT/'docs'/name).read_bytes())
    note='''> **2026-10-12 VL 发布核心独立验收候选 0.9.0+vl.preview.1：** 按已确认设计切至 `codex/bite`，原基线 `22fae25` 已另存 `codex/bite-before-vl-20261012`，飞书分支与旧包保留。VL 单篇生命周期接入单篇和串行计划，旧网页链/拼音资源退出源码及打包；提交意图、无 ID 成功、待核实暂停、成功后异常防重发已接线。schema 18 和非发布核心保留。离线全套 426 通过，8 项沙箱受阻 Demo 独立复测通过；发布专项 105 通过，补充故障专项 19 通过。EXE 隔离启动、79 模块源码比对、255 文件 ZIP 校验通过。候选 `dist/VL验收-20261012-01/小红书助手-VL验收版/启动独立验收.cmd`；不含正式资料。**16 项依赖已对齐原包，但 pywin32 及少数间接依赖版本仍缺原证据，真实发布未验收，不宣称迁移全部完成。** 未连接真实浏览器、打开正式库、提交或推送。详见 [实施与验收记录](docs/VL核心移植实施与验收-20261012.md)。

'''
    for name in ['开发进度.md','开发交接说明.md']:
        path=ROOT/name
        text=path.read_text('utf-8')
        if not text.startswith('> **2026-10-12 VL 发布核心'):path.write_text(note+text,'utf-8')
    files={p.relative_to(directory).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*') if p.is_file()}
    temp=archive.with_suffix('.zip.tmp')
    with zipfile.ZipFile(temp,'x',compression=zipfile.ZIP_DEFLATED) as out:
        for name in files:out.write(directory/name,directory.name+'/'+name)
    with zipfile.ZipFile(temp) as check:
        assert check.testzip() is None
        assert len(check.namelist())==len(files)
        for name,digest in files.items():assert hashlib.sha256(check.read(directory.name+'/'+name)).hexdigest()==digest
    temp.replace(archive)
    report['zip_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
    report['files']=len(files)
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps({'files':len(files),'zip_sha256':report['zip_sha256']}))


if __name__=='__main__':main()
