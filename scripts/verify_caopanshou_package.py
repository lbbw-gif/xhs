"""Read-only candidate inspection. Never executes the EXE or imports its code."""
import argparse
import hashlib
import json
from pathlib import Path
from types import CodeType
from PyInstaller.archive.readers import CArchiveReader


def shape(code):
    return (code.co_code, code.co_names, code.co_varnames, code.co_freevars,
            code.co_cellvars, code.co_exceptiontable,
            tuple(shape(c) if isinstance(c, CodeType) else c for c in code.co_consts))


def verify(exe, root):
    archive = CArchiveReader(str(exe))
    pyz = archive.open_embedded_archive('PYZ.pyz')
    modules = sorted(n for n in pyz.toc if n.startswith('xhs_assistant'))
    problems = []
    for name in modules:
        if any(x in name for x in ('vl_core','vl_publication','vl_simulation')):
            problems.append('retired module: '+name)
        source = root.joinpath(*name.split('.'))
        source = source / '__init__.py' if source.is_dir() else source.with_suffix('.py')
        if not source.is_file():
            problems.append('missing source: '+name)
            continue
        packaged = pyz.extract(name)
        expected = compile(source.read_bytes(), packaged.co_filename, 'exec', optimize=0)
        if shape(packaged) != shape(expected):
            problems.append('source mismatch: '+name)
    for source in (root/'xhs_assistant/caopanshou_core').glob('*.py'):
        name = 'xhs_assistant.caopanshou_core' + ('.'+source.stem if source.stem!='__init__' else '')
        if name not in modules:
            problems.append('missing core: '+name)
    for path in exe.parent.rglob('*'):
        if path.is_file() and (path.suffix.lower() in ('.db','.sqlite','.log') or
                              path.name in ('settings.json','ai-settings.json','provenance-settings.json','github-settings.json','browser-settings.json','caopanshou-publish-settings.json')):
            problems.append('private/runtime file: '+str(path.relative_to(exe.parent)))
    return {'passed':not problems,'exe':str(exe.resolve()),
            'sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),
            'application_modules':len(modules),'problems':problems,
            'scope':'Static candidate/source inspection only, no execution or network'}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('exe',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=verify(args.exe,Path(__file__).resolve().parents[1])
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True))
    raise SystemExit(0 if result['passed'] else 1)
