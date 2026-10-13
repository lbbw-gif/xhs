"""Verify a standalone candidate, then create a checked ZIP. Never loads real data."""
import argparse
import hashlib
import json
import marshal
import subprocess
import zipfile
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    parser.add_argument('--self-test',required=True,type=Path)
    parser.add_argument('--replace-generated',action='store_true')
    parser.add_argument('--regular', action='store_true', help='Normal application package, no isolated demo launcher')
    parser.add_argument('--manual', action='store_true', help='Independent manual-note application')
    parser.add_argument('--report',type=Path,default=ROOT/'artifacts/vl-migration/package-check.json')
    args=parser.parse_args()
    directory=args.directory.resolve()
    assert directory.is_relative_to((ROOT/'dist').resolve())
    exe=directory/('小红书助手-手动笔记版.exe' if args.manual else '小红书助手.exe' if args.regular else '小红书助手-VL验收版.exe')
    archive=CArchiveReader(str(exe)).open_embedded_archive('PYZ.pyz')
    forbidden={'browser_fill','text_input','windows_clipboard','scoped_publication','local_fill','publication_receipt',
               'xhs_page','bitbrowser','track_browser','plan_publisher','workbench_publisher','pointer','pointer_motion','image_upload',
               'topic_search','product_search','shadow_publish_button','publication_controls','window4','local_cdp'}
    assert not any(n.startswith('playwright') or (n.startswith('xhs_assistant.') and n.split('.')[-1] in forbidden) for n in archive.toc)
    verified=[]
    for name in archive.toc:
        if not (name=='xhs_assistant' or name.startswith('xhs_assistant.')):continue
        path=ROOT/(name.replace('.','/')+'.py')
        if not path.exists():path=ROOT/name.replace('.','/')/'__init__.py'
        code=archive.extract(name)
        expected=compile(path.read_text('utf-8'),code.co_filename,'exec',dont_inherit=True)
        # Code equality recursively compares instructions/constants; marshal's
        # interned-string reference encoding can differ after archive loading.
        assert code==expected, name
        verified.append(name)
    assert 'xhs_assistant.vl_core.rpa_publish_orchestrator' in verified
    assert not any('pinyin' in str(p).lower() or p.name in ('settings.json','browser-settings.json','xhs.sqlite3') for p in directory.rglob('*'))
    assert not args.self_test.exists()
    result=subprocess.run([str(exe),'--self-test',str(args.self_test.resolve())],cwd=directory,
                          capture_output=True,timeout=90)
    assert result.returncode==0, (result.returncode,result.stderr.decode(errors='replace'))
    health=json.loads((args.self_test/'self-test.json').read_text('utf-8'))
    assert health['passed'] and health['health']['schema_version']==18
    assert health['edition']==('manual-notes' if args.manual else 'standard')
    if args.manual:
        (directory/'使用说明.txt').write_text('小红书助手 · 手动笔记版（不挂商品）\n双击“小红书助手-手动笔记版.exe”。默认使用包旁“手动笔记工作区”，自动建立手动笔记赛道；不打开原商品版资料。\n1. 内容制作 → 新建笔记，填写标题/正文/话题并添加参考图。\n2. 确认文案 → 图片制作 → 准备任务包，填写修改/生成要求；补充参考可留空。\n3. 复制 Codex 制图指令，粘贴到已安装 xhs-app-image-assistant Skill 的 Codex。它按参考图和要求生成，不默认替换耳饰。\n4. 回应用刷新并采用成品 → 去暗水印 → 确认成稿。去暗水印继续使用本机 ImageMarkCleaner，本包不包含模型；必要时在系统设置指定已有 EXE。\n5. 管理赛道绑定窗口，在发布工作台明确连接后发布；商品步骤跳过。\n保留完整图片和文案版本、任务包、备份和发布记录。真实 AI/暗水印引擎/平台发布本次未调用；离线通过不代表平台违规问题已解决。\n','utf-8')
    elif args.regular:
        (directory/'使用说明.txt').write_text('小红书助手 · VL 发布核心\n请先关闭旧版本，双击“小红书助手.exe”启动完整应用。\n首次启动是空资料库：在“数据与备份”中点击“切换数据目录”，选择原资料目录（包含 xhs.sqlite3 的文件夹），即可使用已有资料。\n本包不携带私人配置或业务资料，不强制模拟发布。启动后默认未连接浏览器，窗口连接和发布由用户手动操作。\n当前版本 0.9.0+vl.preview.1，打包和离线验证通过，真实编辑发布尚未验收，不代表已经确认不会触发平台警告。\n','utf-8')
    else:
        (directory/'启动独立验收.cmd').write_bytes(('@echo off\r\nchcp 65001 >nul\r\n"%~dp0小红书助手-VL验收版.exe" --data-dir "%~dp0验收资料"\r\n').encode('utf-8'))
        (directory/'验收说明.txt').write_text('VL 独立验收候选版 0.9.0+vl.preview.1\n请使用“启动独立验收.cmd”，创建包旁独立验收资料；不要直接选择正式资料。\n真实图文发布尚未验收，原依赖版本仍有待核实项。\n设计、已完成工作、测试和边界见随包实施文档。\n','utf-8')
    docs=directory/'开发说明';docs.mkdir(exist_ok=True)
    for name in ['发布功能大换代设计-VL核心移植-20261012.md','VL核心移植实施与验收-20261012.md',
                 'VL发布全流程复核-20261012.md','vl-source-manifest.json','vl-alignment-evidence.json','vl-retired-files.json']:
        (docs/name).write_bytes((ROOT/'docs'/name).read_bytes())
    if args.manual:
        name='手动笔记独立版-20261013.md'
        (docs/name).write_bytes((ROOT/'docs'/name).read_bytes())
    zip_path=directory.parent/(directory.name+'.zip')
    if zip_path.exists():
        assert args.replace_generated
        old=json.loads(args.report.read_text('utf-8'))
        assert Path(old['zip'])==zip_path and hashlib.sha256(zip_path.read_bytes()).hexdigest()==old['zip_sha256']
    files={p.relative_to(directory).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*') if p.is_file()}
    temporary_zip=zip_path.with_suffix('.zip.tmp')
    with zipfile.ZipFile(temporary_zip,'x',compression=zipfile.ZIP_DEFLATED) as out:
        for name in files:out.write(directory/name,directory.name+'/'+name)
    with zipfile.ZipFile(temporary_zip) as archive_zip:
        assert archive_zip.testzip() is None
        for name,digest in files.items():assert hashlib.sha256(archive_zip.read(directory.name+'/'+name)).hexdigest()==digest
    temporary_zip.replace(zip_path)
    report=dict(exe=str(exe),zip=str(zip_path),verified_modules=len(verified),files=len(files),
                exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),zip_sha256=hashlib.sha256(zip_path.read_bytes()).hexdigest(),
                startup=health,legacy_engine_in_archive=False,private_settings_in_archive=False)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='startup'},ensure_ascii=False))


if __name__=='__main__':main()
