"""Distribute an explicitly confirmed note to selected local sync folders."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import uuid4

from .android_motion import FORMATS, split_motion_photo, without_motion_index, write_motion_photo
from .library import encode, now, sha
from .note_android_live import NoteAndroidLive, batch_profile
from .review import Review
from .topics import parse_topics


ACCOUNTS = 'mobile_distribution_accounts'
LIVE_FORMATS = {profile: FORMATS[profile] for profile in ('universal', 'huawei')}
INVALID_FOLDER_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_FOLDER_NAMES = re.compile(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]', re.IGNORECASE)


def account_folder_name(name):
    label = INVALID_FOLDER_CHARS.sub('', name).strip().rstrip(' .') or '账号'
    # Leave room for a collision suffix within the Windows component limit.
    label = label.encode('utf-16-le')[:480].decode('utf-16-le', errors='ignore').rstrip(' .')
    if RESERVED_FOLDER_NAMES.fullmatch(label.split('.', 1)[0].rstrip()):
        label = '_' + label
    return label


def get_meta(c, key, default=None):
    row = c.execute('SELECT value FROM app_meta WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_meta(c, key, value):
    c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', (key, encode(value)))


def live_format(account):
    return account.get('live_format', 'universal')


def package_version(version, profile):
    if profile == 'universal':
        return version
    return sha256(encode([version, 'live-format-v1', profile]).encode('utf-8')).hexdigest()


def distribution_versions(review, batch, product_id):
    legacy = sha256(encode([review, batch]).encode('utf-8')).hexdigest()
    versions = [legacy]
    if product_id:
        for format_name in ('商品ID.txt', '发布文案.txt+商品ID'):
            versions.append(sha256(encode([legacy, format_name, product_id]).encode('utf-8')).hexdigest())
    return versions


def dispatch_records(c, versions):
    for version in versions:
        for profile in LIVE_FORMATS:
            yield get_meta(c, 'mobile_dispatch:' + package_version(version, profile), {})


def dispatched_drafts(c, track):
    """Read successful local deliveries, including packages predating per-note history."""
    sent = {key for (key,) in c.execute("""
        SELECT d.id FROM drafts d WHERE d.track_id=? AND (
            EXISTS (SELECT 1 FROM app_meta m WHERE m.key='mobile_last_dispatch:' || d.id
                    AND m.value<>'{}')
            OR EXISTS (SELECT 1 FROM qianfan_dispatch q WHERE q.draft_id=d.id))
        """, (track,))}
    for key, review, snapshot, batch in c.execute("""
        SELECT d.id, r.id, r.snapshot, m.value FROM drafts d
        JOIN reviews r ON r.draft_id=d.id
        JOIN app_meta m ON m.key='mobile_live_review:' || r.id
        WHERE d.track_id=?
        """, (track,)):
        if key in sent:
            continue
        snapshot = json.loads(snapshot)
        product_id = (snapshot['product'].get('external_id') or '').strip()
        if snapshot.get('publication_mode') == 'manual_no_product':
            product_id = ''
        versions = distribution_versions(review, json.loads(batch), product_id)
        for records in dispatch_records(c, versions):
            if any(r.get('state') in ('written', 'existing') for r in records.values()):
                sent.add(key)
                break
    return sent


class MobileDistribution:
    def __init__(self, library):
        self.library = library
        self.db = library.db

    def accounts(self):
        return self.db.submit(lambda c: get_meta(c, ACCOUNTS, [])).result()

    def _folder(self, value):
        path = Path(value).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise ValueError('请选择一个已存在的本机文件夹。')
        path = path.resolve()
        root = self.library.root.resolve()
        if str(path).startswith('\\\\') or path == path.parent or root.is_relative_to(path):
            raise ValueError('请选择单个账号的本机专属文件夹。')
        if path.is_relative_to(root) and not path.parent.is_relative_to(root / '手机分发'):
            raise ValueError('资料目录内请使用「手机分发」下的账号专属文件夹。')
        return path

    def save_account(self, name, folder=None, identity=None):
        name = name.strip()
        if not name:
            raise ValueError('请填写账号名称。')
        created = None

        def save(c):
            nonlocal created
            c.execute('BEGIN IMMEDIATE')
            accounts = get_meta(c, ACCOUNTS, [])
            previous = next((account for account in accounts if account['id'] == identity), None)
            if identity and previous is None:
                raise ValueError('账号设置已变化，请重新打开。')
            others = [account for account in accounts if account['id'] != identity]
            if any(account['name'].casefold() == name.casefold() for account in others):
                raise ValueError('已有同名账号，请使用能区分的名称。')
            occupied = [(account, Path(account['folder']).resolve()) for account in others]
            if previous or folder is not None:
                path = self._folder(folder if folder is not None else previous['folder'])
            else:
                root = self.library.root.resolve() / '手机分发'
                if root.resolve() != root:
                    raise ValueError('「手机分发」目录指向了其他位置，请检查目录设置。')
                if any(root.is_relative_to(other) for _, other in occupied):
                    raise ValueError('「手机分发」与已有账号目录重叠，请检查目录设置。')
                root.mkdir(exist_ok=True)
                label = account_folder_name(name)
                number = 1
                while True:
                    path = root / (label if number == 1 else f'{label} ({number})')
                    if not any(path.is_relative_to(other) or other.is_relative_to(path)
                               for _, other in occupied):
                        try:
                            path.mkdir()
                        except FileExistsError:
                            pass
                        else:
                            created = path
                            path = self._folder(path)
                            break
                    number += 1
            for account, other in occupied:
                if path.is_relative_to(other) or other.is_relative_to(path):
                    raise ValueError(f'同步文件夹与「{account["name"]}」的目录重叠。')
            prior = next((account for account in accounts if account['id'] == identity), {})
            new = dict(prior, id=identity or uuid4().hex, name=name, folder=str(path))
            if identity:
                accounts = [new if account['id'] == identity else account for account in accounts]
            else:
                accounts.append(new)
            set_meta(c, ACCOUNTS, accounts)
            return new

        with self.library.lock:
            try:
                return self.db.submit(save).result()
            except Exception:
                if created is not None:
                    try:
                        created.rmdir()
                    except OSError:
                        pass
                raise

    def bind_qianfan(self, identity, platform_id):
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            accounts = get_meta(c, ACCOUNTS, [])
            account = next((item for item in accounts if item['id'] == identity), None)
            if account is None or (platform_id and not c.execute(
                    'SELECT 1 FROM qianfan_notes WHERE account_id=?', (platform_id,)).fetchone()):
                raise ValueError('手机账号或千帆账号不存在。')
            account['platform_id'] = platform_id
            set_meta(c, ACCOUNTS, accounts)
        self.db.submit(save).result()

    def set_live_format(self, identity, profile):
        if profile not in LIVE_FORMATS:
            raise ValueError('请选择支持的 Live 格式。')

        def save(c):
            c.execute('BEGIN IMMEDIATE')
            accounts = get_meta(c, ACCOUNTS, [])
            account = next((item for item in accounts if item['id'] == identity), None)
            if account is None:
                raise ValueError('手机设置已变化，请重新打开。')
            account['live_format'] = profile
            set_meta(c, ACCOUNTS, accounts)

        self.db.submit(save).result()

    def remove_account(self, identity):
        def remove(c):
            c.execute('BEGIN IMMEDIATE')
            set_meta(c, ACCOUNTS, [account for account in get_meta(c, ACCOUNTS, [])
                                   if account['id'] != identity])
        self.db.submit(remove).result()

    def _confirmed(self, c, track, key, motion, *, verify):
        approved = c.execute('SELECT id,snapshot FROM reviews WHERE draft_id=? AND valid=1',
                             (key,)).fetchone()
        if not approved:
            return None
        review, snapshot = approved[0], json.loads(approved[1])
        live = NoteAndroidLive(self.library, key)
        batch = live.saved_batch()
        if not batch or get_meta(c, 'mobile_live_review:' + review) != batch:
            return None
        versions = [image['version_id'] for image in snapshot['images']]
        files = live.current_files(versions, motion, verify=verify)
        if not files or Review._snapshot(c, track, key) != snapshot:
            return None
        if verify and Review(self.library).errors(snapshot):
            return None
        product_id = (snapshot['product'].get('external_id') or '').strip()
        if snapshot.get('publication_mode') == 'manual_no_product':
            product_id = ''
        versions = distribution_versions(review, batch, product_id)
        return snapshot, files, batch['files'], versions[-1], product_id, versions, batch_profile(batch)

    def ready(self, track, key, motion):
        return self.db.submit(lambda c: bool(self._confirmed(c, track, key, motion, verify=False))).result()

    def account_status(self, track, key, motion):
        def read(c):
            current = self._confirmed(c, track, key, motion, verify=False)
            if not current:
                return {}
            records = {profile: get_meta(c, 'mobile_dispatch:' + package_version(current[3], profile), {})
                       for profile in LIVE_FORMATS}
            return {account['id']: record for account in get_meta(c, ACCOUNTS, [])
                    if (record := records.get(live_format(account), {}).get(account['id']))}
        return self.db.submit(read).result()

    @staticmethod
    def _last_dispatch(c, key, current):
        history = get_meta(c, 'mobile_last_dispatch:' + key, {})
        for records in dispatch_records(c, reversed(current[5])):
            for identity, record in records.items():
                if record['state'] not in ('written', 'existing') or not record.get('time'):
                    continue
                times = history.setdefault(identity, {})
                times.setdefault(record['folder'], record['time'])
        return history

    def last_dispatch(self, track, key, motion):
        def read(c):
            current = self._confirmed(c, track, key, motion, verify=False)
            return self._last_dispatch(c, key, current) if current else {}
        return self.db.submit(read).result()

    def latest_account_dispatches(self):
        """Latest successful dispatch for each phone account across the library."""
        def read(c):
            latest = {}

            def include(identity, timestamp):
                try:
                    time = datetime.fromisoformat(timestamp)
                except (TypeError, ValueError):
                    return
                if time.tzinfo is None:
                    time = time.replace(tzinfo=timezone.utc)
                if identity not in latest or time > latest[identity]:
                    latest[identity] = time

            for (value,) in c.execute("SELECT value FROM app_meta WHERE key GLOB 'mobile_last_dispatch:*'"):
                for identity, folders in json.loads(value).items():
                    for timestamp in folders.values():
                        include(identity, timestamp)
            # Older versions did not always save a per-note history entry.
            for (value,) in c.execute("SELECT value FROM app_meta WHERE key GLOB 'mobile_dispatch:*'"):
                for identity, record in json.loads(value).items():
                    if record.get('state') == 'written':
                        include(identity, record.get('time'))
            return latest
        return self.db.submit(read).result()

    def distribute(self, track, key, motion, selected):
        if len(selected) != 1:
            raise ValueError('每次分发请选择一个账号目录。')

        def deliver(c):
            c.execute('BEGIN IMMEDIATE')
            current = self._confirmed(c, track, key, motion, verify=True)
            if not current:
                raise ValueError('当前成稿或实况已变化，请核对后重新确认成稿。')
            snapshot, files, hashes, version, product_id, _, assigned = current
            history = self._last_dispatch(c, key, current)
            settings = {account['id']: account for account in get_meta(c, ACCOUNTS, [])}
            if any(settings.get(account['id']) != account for account in selected):
                raise ValueError('账号或目录已变化，请重新选择账号。')
            account = selected[0]
            profile = live_format(account)
            if profile not in LIVE_FORMATS:
                raise ValueError('手机设置中的 Live 格式无效。')
            if assigned and profile != assigned:
                raise ValueError(f'当前笔记使用{LIVE_FORMATS[assigned]}，请选择相同 Live 格式的账号。')
            delivery_version = package_version(version, profile)
            record_key = 'mobile_dispatch:' + delivery_version
            records = get_meta(c, record_key, {})
            results = []
            for account in selected:
                result = dict(name=account['name'], folder=account['folder'], time=now())
                cached = records.get(account['id'], {})
                cached_hashes = cached.get('media_hashes') if cached.get('folder') == account['folder'] else None
                try:
                    folder = self._folder(account['folder'])
                    # Recheck canonical paths in case an account folder was replaced by a junction.
                    if folder != Path(account['folder']):
                        raise ValueError('账号目录的实际位置已变化，请重新绑定。')
                    args = (folder, key, snapshot['copy'], files, hashes, delivery_version, product_id)
                    if profile == 'huawei' and not assigned:
                        target, reused = self._write_note(*args, huawei=True, cached_hashes=cached_hashes)
                        result['media_hashes'] = {name: sha(target / name) for name in hashes}
                    else:
                        target, reused = self._write_note(*args)
                    result.update(state='existing' if reused else 'written', path=str(target))
                    times = history.setdefault(account['id'], {})
                    if not reused:
                        times[account['folder']] = result['time']
                    else:
                        if cached.get('folder') == account['folder'] and cached.get('state') in ('written', 'existing'):
                            result['time'] = cached.get('time') or result['time']
                        result['time'] = times.setdefault(account['folder'], result['time'])
                    if account.get('platform_id') and product_id and not reused:
                        c.execute('INSERT OR IGNORE INTO qianfan_dispatch VALUES (?,?,?,?,?,?,?)',
                                  (key, version, account['platform_id'], product_id, snapshot['copy']['title'],
                                   result['time'], encode(snapshot)))
                except (OSError, ValueError) as exc:
                    result.update(state='failed', error=str(exc))
                    if profile == 'huawei' and cached_hashes:
                        result['media_hashes'] = cached_hashes
                records[account['id']] = result
                results.append(result)
            set_meta(c, record_key, records)
            set_meta(c, 'mobile_last_dispatch:' + key, history)
            return results

        with self.library.lock:
            return self.db.submit(deliver).result()

    @staticmethod
    def _write_note(folder, key, copy, files, hashes, version, product_id, *, huawei=False, cached_hashes=None):
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', copy['title']).strip(' .')[:36] or '笔记'
        target = folder / f'{title}_{key[:8]}_{version[:12]}'
        topics = ' '.join('#' + topic for topic in parse_topics(copy['topics']))
        text = '\n\n'.join(part for part in (copy['title'], copy['body'], topics, product_id) if part) + '\n'
        content = text.encode('utf-8-sig')
        text_hash = sha256(content).hexdigest()

        def complete(directory, media_hashes):
            expected = {**media_hashes, '发布文案.txt': text_hash}
            return {file.name for file in directory.iterdir()} == set(expected) and all(
                (directory / name).is_file() and sha(directory / name) == digest
                for name, digest in expected.items()
            )

        known_hashes = cached_hashes if huawei else hashes
        if target.exists() and known_hashes:
            if target.is_dir() and complete(target, known_hashes):
                return target, True
            raise ValueError(f'已有同名目录但内容不完整或已修改，请检查：{target}')
        # Stage beside the account folder on the same disk, outside its sync tree.
        with TemporaryDirectory(prefix='.xhs-dispatch-', dir=folder.parent) as work:
            staged = Path(work) / target.name
            staged.mkdir()
            for file in files:
                if huawei:
                    cover, video = split_motion_photo(file.read_bytes())
                    write_motion_photo(staged, file.stem.removesuffix('_MP'), 'huawei',
                                       without_motion_index(cover), video, 0, None)
                else:
                    copyfile(file, staged / file.name)
            (staged / '发布文案.txt').write_bytes(content)
            media_hashes = {name: sha(staged / name) for name in hashes} if huawei else hashes
            if not complete(staged, media_hashes):
                raise ValueError('写入校验失败，请重试。')
            if target.exists():
                if target.is_dir() and complete(target, media_hashes):
                    return target, True
                raise ValueError(f'已有同名目录但内容不完整或已修改，请检查：{target}')
            staged.rename(target)
        return target, False
