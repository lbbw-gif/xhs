"""Verify the unique 0.9.13 release; carry only its local data directory setting."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
release = ROOT/'dist/文案超时修复版-0.9.13-20261022-02'
directory = release/'小红书助手'
archive = release/'小红书助手-0.9.13.zip'
previous = json.loads((ROOT/'artifacts/latest-build.json').read_text(encoding='utf-8-sig'))
settings = json.loads((Path(previous['executable']).parent/'settings.json').read_text(encoding='utf-8-sig'))
assert set(settings) == {'data_dir'} and Path(settings['data_dir']).is_absolute()
check = json.loads((ROOT/'artifacts/ai-copy-recovery-package.json').read_text(encoding='utf-8'))
startup = json.loads((ROOT/'artifacts/ai-copy-recovery-startup-02/self-test.json').read_text(encoding='utf-8'))
assert check['passed'] and startup['passed'] and startup['version'] == '0.9.13'
assert startup['ai_worker_ready'] and startup['health']['schema_version'] == 19
assert not archive.exists()
files = sorted(p for p in directory.rglob('*') if p.is_file())
assert files
private = {'settings.json', 'ai-settings.json', 'browser-settings.json', 'caopanshou-publish-settings.json'}
assert not any(p.name in private or p.suffix.lower() in ('.db', '.sqlite', '.sqlite3', '.log') for p in files)
with ZipFile(archive, 'x', ZIP_DEFLATED) as z:
    for p in files:
        z.write(p, p.relative_to(release).as_posix())
with ZipFile(archive) as z:
    assert z.testzip() is None and len(z.infolist()) == len(files)
    for p in files:
        assert hashlib.sha256(z.read(p.relative_to(release).as_posix())).digest() == hashlib.sha256(p.read_bytes()).digest()
report = dict(version='0.9.13', edition='standard', executable=str(directory/'小红书助手.exe'),
              archive=str(archive), file_count=len(files), crc_passed=True, sha256_each_passed=True,
              archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
              packaged_self_test=str(ROOT/'artifacts/ai-copy-recovery-startup-02/self-test.json'))
encoded = json.dumps(report, ensure_ascii=False, indent=2)
(ROOT/'artifacts/ai-copy-recovery-zip-check.json').write_text(encoded, encoding='utf-8')
(ROOT/'artifacts/latest-build.json').write_text(encoded, encoding='utf-8')
# The portable ZIP excludes this remembered local data path.
target = directory/'settings.json'
assert not target.exists()
target.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(report, ensure_ascii=True))
