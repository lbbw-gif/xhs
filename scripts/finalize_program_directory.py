"""Finalize a validated program directory without creating a delivery archive."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('exe',type=Path)
    parser.add_argument('--source-check',type=Path,required=True)
    parser.add_argument('--startup-check',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    exe=args.exe.resolve();directory=exe.parent
    assert exe.is_file() and directory.is_relative_to(ROOT/'dist')
    assert not list(directory.parent.glob('*.zip')), 'Directory delivery must not create a ZIP'
    previous=json.loads((ROOT/'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
    settings=json.loads((Path(previous['executable']).parent/'settings.json').read_text(encoding='utf-8-sig'))
    assert set(settings)=={'data_dir'} and Path(settings['data_dir']).is_absolute()
    source=json.loads(args.source_check.read_text(encoding='utf-8'))
    startup=json.loads(args.startup_check.read_text(encoding='utf-8'))
    from xhs_assistant import __version__
    assert source['passed'] and Path(source['exe']).resolve()==exe
    assert hashlib.sha256(exe.read_bytes()).hexdigest()==source['sha256']
    assert startup['passed'] and startup['version']==__version__
    assert startup['ai_worker_ready'] and startup['media_worker_ready']
    private={'settings.json','ai-settings.json','provenance-settings.json','github-settings.json','component-updates.json',
             'browser-settings.json','caopanshou-publish-settings.json'}
    files=sorted(p for p in directory.rglob('*') if p.is_file())
    assert files and not any(p.name in private or p.suffix.lower() in ('.db','.sqlite','.sqlite3','.log') for p in files)
    # Only the remembered local path is carried. Never open its database or copy credentials.
    (directory/'settings.json').write_text(json.dumps(settings,ensure_ascii=False,indent=2),encoding='utf-8')
    files=sorted(p for p in directory.rglob('*') if p.is_file())
    hashes={p.relative_to(directory).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    manifest=args.output.with_suffix('.files.json')
    manifest.write_text(json.dumps(hashes,ensure_ascii=False,indent=2),encoding='utf-8')
    recorded=json.loads(manifest.read_text(encoding='utf-8'))
    assert set(recorded)=={p.relative_to(directory).as_posix() for p in files}
    assert all(hashlib.sha256((directory/name).read_bytes()).hexdigest()==digest for name,digest in recorded.items())
    report={'version':__version__,'edition':'standard','executable':str(exe),'archive':None,
        'delivery':'program_directory','file_count':len(files),'sha256_each_passed':True,
        'file_manifest':str(manifest.resolve()),'source_check':str(args.source_check.resolve()),
        'packaged_self_test':str(args.startup_check.resolve())}
    encoded=json.dumps(report,ensure_ascii=False,indent=2)
    args.output.write_text(encoded,encoding='utf-8')
    (ROOT/'artifacts/latest-build.json').write_text(encoded,encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
