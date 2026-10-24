"""Package validated 0.9.14; keep local data-path memory out of the portable ZIP."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[1]
RELEASE=ROOT/'dist/图片随机与溯源检测版-0.9.14-20261023-05'
DIRECTORY=RELEASE/'小红书助手'
ARCHIVE=RELEASE/'小红书助手-0.9.14.zip'


def main():
    previous=json.loads((ROOT/'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
    settings=json.loads((Path(previous['executable']).parent/'settings.json').read_text(encoding='utf-8-sig'))
    assert set(settings)=={'data_dir'} and Path(settings['data_dir']).is_absolute()
    source=json.loads((ROOT/'artifacts/media-package-delivery-source.json').read_text(encoding='utf-8'))
    startup=json.loads((ROOT/'artifacts/media-packaged-startup-05/self-test.json').read_text(encoding='utf-8'))
    assert source['passed'] and startup['passed'] and startup['version']=='0.9.14'
    assert startup['health']['schema_version']==20 and startup['ai_worker_ready'] and startup['media_worker_ready']
    assert Path(source['exe'])==DIRECTORY/'小红书助手.exe'
    assert not ARCHIVE.exists()
    private={'settings.json','ai-settings.json','provenance-settings.json','component-updates.json',
             'browser-settings.json','caopanshou-publish-settings.json'}
    files=sorted(p for p in DIRECTORY.rglob('*') if p.is_file())
    assert files and not any(p.name in private or p.suffix.lower() in ('.db','.sqlite','.sqlite3','.log') for p in files)
    with ZipFile(ARCHIVE,'x',ZIP_DEFLATED) as zipped:
        for path in files:zipped.write(path,path.relative_to(RELEASE).as_posix())
    with ZipFile(ARCHIVE) as zipped:
        assert zipped.testzip() is None and len(zipped.infolist())==len(files)
        for path in files:
            assert hashlib.sha256(zipped.read(path.relative_to(RELEASE).as_posix())).digest()==hashlib.sha256(path.read_bytes()).digest()
    report={'version':'0.9.14','edition':'standard','executable':str(DIRECTORY/'小红书助手.exe'),
        'archive':str(ARCHIVE),'file_count':len(files),'crc_passed':True,'sha256_each_passed':True,
        'archive_sha256':hashlib.sha256(ARCHIVE.read_bytes()).hexdigest(),
        'packaged_self_test':str(ROOT/'artifacts/media-packaged-startup-05/self-test.json')}
    encoded=json.dumps(report,ensure_ascii=False,indent=2)
    (ROOT/'artifacts/media-zip-check.json').write_text(encoded,encoding='utf-8')
    (ROOT/'artifacts/latest-build.json').write_text(encoded,encoding='utf-8')
    assert not (DIRECTORY/'settings.json').exists()
    (DIRECTORY/'settings.json').write_text(json.dumps(settings,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
