"""Read original archives without execution; record source/config/dependency provenance."""
import ast
import dis
import hashlib
import importlib.metadata
import json
import subprocess
from pathlib import Path
from PyInstaller.archive.readers import CArchiveReader

ROOT=Path(__file__).resolve().parents[1]
ORIGINAL=Path('F:/小红书6.0-饰品/自动批量发布工具-VL.6.5.6/main.exe')
RECOVERY=Path('C:/Users/X/Documents/Codex/2026-10-12/bitbrowser-core-recovery/outputs/bitbrowser-core-recovery')


def main():
    digest=hashlib.sha256(ORIGINAL.read_bytes()).hexdigest()
    assert digest=='274e6b19bd1b6d014d72b7cfd552e88457e021c73736776ecbd7de1e0a51f215'
    archive=CArchiveReader(str(ORIGINAL)).open_embedded_archive('PYZ.pyz')
    versions={'DrissionPage':('DrissionPage.version','4.1.1.4'),'psutil':('psutil','7.2.2'),
        'pyperclip':('pyperclip','1.11.0'),'requests':('requests.__version__','2.32.5'),
        'websocket-client':('websocket','1.9.0'),'DrissionGet':('DrissionGet','1.2.1'),
        'DrissionRecord':('DrissionRecord','2.0.1'),'urllib3':('urllib3._version','2.6.3'),
        'tldextract':('tldextract._version','5.3.1'),'filelock':('filelock.version','3.29.0'),
        'charset-normalizer':('charset_normalizer.version','3.4.4'),'certifi':('certifi','2026.01.04'),
        'cssselect':('cssselect','1.4.0'),'lxml':('lxml','6.1.0'),'idna':('idna.package_data','3.11'),
        'openpyxl':('openpyxl._constants','3.1.5')}
    deps=[]
    for package,(module,version) in versions.items():
        code=archive.extract(module)
        assert version in code.co_consts, (package,version)
        from packaging.version import Version
        installed=importlib.metadata.version(package)
        deps.append(dict(package=package,original_version=version,original_module=module,
                         installed=installed,match=Version(installed)==Version(version)))
    baseline=subprocess.check_output(['git','rev-parse','codex/bite-before-vl-20261012'],cwd=ROOT,text=True).strip()
    core=ROOT/'xhs_assistant/vl_core'
    modules={p.stem:hashlib.sha256(p.read_bytes()).hexdigest() for p in core.glob('*.py')}
    forbidden=('playwright','text_input','xhs_page','browser_fill','plan_publisher','workbench_publisher')
    for path in (ROOT/'xhs_assistant').rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text('utf-8'))):
            if isinstance(node,ast.ImportFrom):
                assert not any(n in (node.module or '').split('.') for n in forbidden), (path,node.module)
            elif isinstance(node,ast.Import):
                assert not any(n in i.name.split('.') for n in forbidden for i in node.names),(path,node)
    record=dict(original_exe_sha256=digest,baseline=baseline,feishu_ref='db285b9',schema_version=18,
        dependencies=deps,core_files=modules,
        unverified=['pywin32 original release metadata absent; original DLL hash recorded, installed 312 is a tested adaptation',
                    'transitive click/requests-file package release metadata absent',
                    'real XHS image publish compatibility and account flow require explicit acceptance'])
    dll=ORIGINAL.parent/'_internal/pywin32_system32/pywintypes312.dll'
    record['original_native_dll']=dict(path=str(dll),sha256=hashlib.sha256(dll.read_bytes()).hexdigest())
    (ROOT/'docs/vl-alignment-evidence.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps({'matched_dependencies':sum(d['match'] for d in deps),'total':len(deps),'old_imports':0}))


if __name__=='__main__':main()
