"""Prepare explicitly confirmed notes for mobile distribution."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import uuid4

from .android_motion import FORMATS, split_motion_photo, without_motion_index, write_motion_photo
from .android_photo_metadata import load_camera_presets, prepare_metadata
from .library import encode, now, sha
from .local_live import DURATION
from .note_android_live import (
    HUAWEI_PRESETS,
    NoteAndroidLive,
    batch_profile,
    normalize_camera_presets,
    tool_paths,
)
from .qianfan import BEIJING
from .review import Review
from .topics import parse_topics


ACCOUNTS = 'mobile_distribution_accounts'
LIVE_FORMATS = {profile: FORMATS[profile] for profile in ('universal', 'huawei')}
INVALID_FOLDER_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_FOLDER_NAMES = re.compile(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]', re.IGNORECASE)


@dataclass(frozen=True)
class MobilePickup:
    directory: TemporaryDirectory
    id: str
    context: tuple
    version: str
    account_id: str
    account_name: str
    account_folder: str
    account_binding: tuple[str, str]
    platform_label: str
    profile: str
    title: str
    body: str
    product_id: str
    files: tuple[Path, ...]

    def close(self):
        self.directory.cleanup()


def publication_topics(copy):
    return ' '.join('#' + topic for topic in parse_topics(copy['topics']))


def managed_account_folders(c, root):
    """Record only account destinations located in the library's own phone tree."""
    base = (root / '手机分发').resolve()
    managed = {}
    for account in get_meta(c, ACCOUNTS, []):
        folder = Path(account['folder']).resolve()
        if folder != base and folder.is_relative_to(base):
            managed[account['id']] = folder.relative_to(base).as_posix()
    return managed


def restore_account_folders(c, target, managed):
    accounts = get_meta(c, ACCOUNTS, [])
    base = target / '手机分发'
    changed = False
    for account in accounts:
        relative = managed.get(account['id'])
        if relative is None:
            continue
        folder = (base / relative).resolve()
        if Path(relative).is_absolute() or folder == base or not folder.is_relative_to(base):
            raise ValueError('备份中的手机分发目录无效。')
        folder.mkdir(parents=True, exist_ok=True)
        account['folder'] = str(folder)
        changed = True
    if changed:
        set_meta(c, ACCOUNTS, accounts)


def stage_media(staged, files, hashes, target_format):
    if target_format:
        _, exiftool, presets_path = tool_paths()
        if target_format == 'huawei':
            presets_path = presets_path.with_name(HUAWEI_PRESETS)
            label = '华为／荣耀'
        else:
            label = '小米／通用'
        if not exiftool.is_file() or not presets_path.is_file():
            raise ValueError(f'{label}实况分发缺少 ExifTool 或{label}拍摄预设，请检查程序目录。')
        presets = normalize_camera_presets(load_camera_presets(presets_path))
    for file in files:
        if target_format:
            data = file.read_bytes()
            if sha256(data).hexdigest() != hashes[file.name]:
                raise ValueError('成稿图片已变化，请重新确认。')
            cover, video = split_motion_photo(data)
            cover = without_motion_index(cover)
            with TemporaryDirectory(prefix='photo-', dir=staged) as work:
                photo = Path(work) / 'cover.jpg'
                photo.write_bytes(cover)
                # Keep the existing cover and make retries produce identical bytes.
                prepare_metadata(exiftool, photo, photo, preserve=False, presets=presets,
                                 stamp_modified=False)
                cover = photo.read_bytes()
            write_motion_photo(staged, file.stem.removesuffix('_MP'), target_format,
                               cover, video, DURATION, None)
        else:
            copyfile(file, staged / file.name)
    return {name: sha(staged / name) for name in hashes} if target_format else hashes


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


def sync_package_version(version, profile, assigned=None):
    if distribution_format(profile, assigned):
        return sha256(encode([version, 'live-format-v2-camera-presets', profile]).encode('utf-8')).hexdigest()
    return package_version(version, profile)


def distribution_format(profile, assigned):
    if profile == 'huawei' or profile != (assigned or 'universal'):
        return profile
    return None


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
            delivery_version = package_version(version, profile)
            converted_version = sync_package_version(version, profile, 'huawei')
            if converted_version != delivery_version:
                yield get_meta(c, 'mobile_dispatch:' + converted_version, {})
            yield get_meta(c, 'mobile_dispatch:' + delivery_version, {})
            yield get_meta(c, 'mobile_pickup_dispatch:' + delivery_version, {})


def dispatched_drafts(c, track, *, draft_ids=None):
    """Read successful deliveries of each note's current approved version."""
    keys = tuple(draft_ids) if draft_ids is not None else None
    if keys == ():
        return set()
    restriction = ' AND d.id IN (' + ','.join('?' for _ in keys) + ')' if keys else ''
    sent = set()
    for key, review, snapshot, batch in c.execute(f"""
        SELECT d.id, r.id, r.snapshot, m.value FROM drafts d
        JOIN reviews r ON r.draft_id=d.id
        JOIN app_meta m ON m.key='mobile_live_review:' || r.id
        WHERE d.track_id=? AND r.valid=1{restriction}
        """, (track, *(keys or ()))):
        snapshot = json.loads(snapshot)
        product_id = (snapshot['product'].get('external_id') or '').strip()
        if snapshot.get('publication_mode') == 'manual_no_product':
            product_id = ''
        versions = distribution_versions(review, json.loads(batch), product_id)
        tracked_versions = {row[0] for row in c.execute(
            'SELECT DISTINCT version FROM qianfan_dispatch WHERE draft_id=?', (key,))}
        if tracked_versions.intersection(versions) or any(
            receipt.get('state') in ('written', 'existing')
            for records in dispatch_records(c, versions) for receipt in records.values()
        ):
            sent.add(key)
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

    def bind_qianfan(self, identity, platform_id='', *, nickname=''):
        from .qianfan import collected_accounts, nickname_key, reconcile

        def save(c):
            c.execute('BEGIN IMMEDIATE')
            accounts = get_meta(c, ACCOUNTS, [])
            account = next((item for item in accounts if item['id'] == identity), None)
            names = collected_accounts(c)
            if account is None or (platform_id and not any(platform_id in ids for ids in names.values())):
                raise ValueError('手机账号或千帆账号不存在。')
            if nickname and (nickname not in names or len(names[nickname]) > 1):
                raise ValueError('该昵称无法唯一对应发布账号，请重新选择。')
            was_bound = account.get('platform_id') or account.get('platform_name') or account.get('qianfan_bound_before')
            account['platform_id'] = platform_id or (next(iter(names[nickname]), '') if nickname else '')
            if nickname and not was_bound:
                self._register_existing_dispatches(c, account, account['platform_id'] or nickname_key(nickname))
            account['platform_name'] = nickname
            account['qianfan_bound_before'] = bool(was_bound or platform_id or nickname)
            set_meta(c, ACCOUNTS, accounts)
            reconcile(c)
        self.db.submit(save).result()

    @staticmethod
    def _register_existing_dispatches(c, account, author):
        from .qianfan import beijing_time, record_dispatch

        for draft, review, raw_snapshot, raw_batch in c.execute('''SELECT r.draft_id,r.id,r.snapshot,m.value
            FROM reviews r JOIN app_meta m ON m.key='mobile_live_review:' || r.id
            WHERE r.valid=1'''):
            snapshot = json.loads(raw_snapshot)
            product = (snapshot['product'].get('external_id') or '').strip()
            if not product or snapshot.get('publication_mode') == 'manual_no_product':
                continue
            versions = distribution_versions(review, json.loads(raw_batch), product)
            for version in versions:
                times = []
                for records in dispatch_records(c, (version,)):
                    receipt = records.get(account['id'], {})
                    if (receipt.get('state') in ('written', 'existing') and receipt.get('time')
                            and receipt.get('folder') == account['folder']):
                        times.extend((receipt.get('first_time', receipt['time']), receipt['time']))
                        times.extend(receipt.get('times_by_day', {}).values())
                for sent_at in sorted(set(times), key=beijing_time):
                    record_dispatch(c, draft, version, author, product, snapshot['copy']['title'],
                                    sent_at, raw_snapshot)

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
        files = live.current_files(versions, motion, verify=verify, connection=c)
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

    def prepare_pickup(self, track, key, motion, account):
        from .qianfan import collected_accounts

        def prepare(c):
            current = self._confirmed(c, track, key, motion, verify=True)
            if not current:
                raise ValueError('当前成稿或实况已变化，请核对后重新确认成稿。')
            if account not in get_meta(c, ACCOUNTS, []):
                raise ValueError('手机设置已变化，请重新选择。')
            profile = live_format(account)
            if profile not in LIVE_FORMATS:
                raise ValueError('手机设置中的 Live 格式无效。')
            platform_id, platform_name = self._pickup_binding(account)
            platform_label = platform_name
            if not platform_label and platform_id:
                names = [name for name, ids in collected_accounts(c).items() if platform_id in ids]
                platform_label = names[0] if len(names) == 1 else '已绑定，昵称待确认'
            snapshot, files, hashes, version, product_id, _, assigned = current
            directory = TemporaryDirectory(prefix='xhs-mobile-pickup-')
            try:
                staged = Path(directory.name)
                conversion = distribution_format(profile, assigned)
                expected = stage_media(staged, files, hashes, conversion)
                paths = tuple(staged / source.name for source in files)
                if not all(sha(path) == expected[path.name] for path in paths):
                    raise ValueError('领取图片校验失败，请重试。')
                copy = snapshot['copy']
                body = '\n\n'.join(part for part in (copy['body'], publication_topics(copy)) if part)
                return MobilePickup(
                    directory=directory, id=uuid4().hex, context=(track, key, motion), version=version,
                    account_id=account['id'], account_name=account['name'], account_folder=account['folder'],
                    account_binding=(platform_id, platform_name), platform_label=platform_label or '未绑定',
                    profile=profile, title=copy['title'], body=body, product_id=product_id, files=paths,
                )
            except BaseException:
                directory.cleanup()
                raise

        with self.library.lock:
            return self.db.submit(prepare).result()

    def pickup_current(self, pickup, *, verify=True):
        def check(c):
            current = self._confirmed(c, *pickup.context, verify=verify)
            return bool(current and current[3] == pickup.version and self._pickup_account(c, pickup))
        return self.db.submit(check).result()

    @staticmethod
    def _pickup_binding(account):
        return account.get('platform_id') or '', account.get('platform_name') or ''

    @classmethod
    def _pickup_account(cls, c, pickup):
        return next((account for account in get_meta(c, ACCOUNTS, [])
                     if account['id'] == pickup.account_id and account['folder'] == pickup.account_folder
                     and account['name'] == pickup.account_name
                     and cls._pickup_binding(account) == pickup.account_binding
                     and live_format(account) == pickup.profile), None)

    def confirm_pickup(self, pickup):
        from .qianfan import beijing_time, day

        def save(c):
            c.execute('BEGIN IMMEDIATE')
            current = self._confirmed(c, *pickup.context, verify=True)
            account = self._pickup_account(c, pickup)
            if not current or current[3] != pickup.version or account is None:
                raise ValueError('成稿或手机设置已变化，请关闭后重新选择。')
            key = pickup.context[1]
            snapshot, _, _, version, product_id, _, _ = current
            record_key = 'mobile_pickup_dispatch:' + package_version(version, pickup.profile)
            records = get_meta(c, record_key, {})
            previous = records.get(account['id'], {})
            if previous.get('pickup_id') == pickup.id:
                return
            timestamp = now()
            folder = account['folder']
            times_by_day = {}
            confirmations = previous.get('qianfan_confirmations', {})
            if previous.get('folder') == folder:
                times_by_day.update(previous.get('times_by_day', {}))
                for sent_at in (previous.get('first_time', previous['time']), previous['time']):
                    times_by_day.setdefault(day(sent_at).isoformat(), sent_at)
            sent_day = day(timestamp).isoformat()
            times_by_day[sent_day] = min(timestamp, times_by_day.get(sent_day, timestamp), key=beijing_time)
            author = self._qianfan_author(account)
            if author and product_id:
                author_times = confirmations.setdefault(author, {})
                author_times[sent_day] = min(timestamp, author_times.get(sent_day, timestamp), key=beijing_time)
            history = self._last_dispatch(c, key, current)
            history.setdefault(account['id'], {})[folder] = timestamp
            records[account['id']] = dict(state='written', folder=folder, time=timestamp,
                                          times_by_day=times_by_day, pickup_id=pickup.id,
                                          qianfan_confirmations=confirmations)
            set_meta(c, record_key, records)
            set_meta(c, 'mobile_last_dispatch:' + key, history)
            self._record_qianfan_dispatch(c, key, version, account, product_id, snapshot, timestamp)

        with self.library.lock:
            self.db.submit(save).result()

    @staticmethod
    def _qianfan_author(account):
        from .qianfan import nickname_key
        nickname = account.get('platform_name')
        return account.get('platform_id') or (nickname_key(nickname) if nickname else '')

    @staticmethod
    def _record_qianfan_dispatch(c, key, version, account, product_id, snapshot, timestamp):
        from .qianfan import reconcile, record_dispatch

        author = MobileDistribution._qianfan_author(account)
        if author and product_id:
            record_dispatch(c, key, version, author, product_id, snapshot['copy']['title'],
                            timestamp, encode(snapshot))
            reconcile(c)

    def account_status(self, track, key, motion):
        def read(c):
            current = self._confirmed(c, track, key, motion, verify=False)
            if not current:
                return {}
            records = {profile: get_meta(c, 'mobile_dispatch:' + sync_package_version(current[3], profile, current[6]), {})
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

    @staticmethod
    def _parse_dispatch_time(timestamp):
        try:
            parsed = datetime.fromisoformat(timestamp)
        except (TypeError, ValueError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    def latest_account_dispatches(self):
        """Latest successful dispatch for each phone account across the library."""
        def read(c):
            latest = {}

            def include(identity, timestamp):
                parsed = self._parse_dispatch_time(timestamp)
                if parsed is not None and (identity not in latest or parsed > latest[identity]):
                    latest[identity] = parsed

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

    @staticmethod
    def _dispatch_key_to_draft(c):
        mapping = {}
        for draft_id, review_id, raw_snapshot, raw_batch in c.execute("""
            SELECT r.draft_id, r.id, r.snapshot, m.value
            FROM reviews r
            JOIN app_meta m ON m.key = 'mobile_live_review:' || r.id
        """):
            try:
                snapshot = json.loads(raw_snapshot)
                batch = json.loads(raw_batch)
            except ValueError:
                continue
            product_id = (snapshot.get('product', {}).get('external_id') or '').strip()
            if snapshot.get('publication_mode') == 'manual_no_product':
                product_id = ''
            for version in distribution_versions(review_id, batch, product_id):
                for profile in LIVE_FORMATS:
                    mapping['mobile_dispatch:' + package_version(version, profile)] = draft_id
                    converted = sync_package_version(version, profile, 'huawei')
                    mapping['mobile_dispatch:' + converted] = draft_id
        return mapping

    def today_account_dispatch_counts(self, day=None):
        """Count distinct notes dispatched to each phone account on the target Beijing date."""
        if day is None:
            current = self._parse_dispatch_time(now()) or datetime.now(timezone.utc)
            target_day = current.astimezone(BEIJING).date()
        else:
            target_day = day

        def read(c):
            counted = {}
            seen_timestamps = set()
            for key, value in c.execute("SELECT key, value FROM app_meta WHERE key GLOB 'mobile_last_dispatch:*'"):
                draft_id = key.removeprefix('mobile_last_dispatch:')
                for identity, folders in json.loads(value).items():
                    for timestamp in folders.values():
                        parsed = self._parse_dispatch_time(timestamp)
                        if parsed is not None and parsed.astimezone(BEIJING).date() == target_day:
                            counted.setdefault(identity, set()).add(('draft', draft_id))
                            seen_timestamps.add((identity, timestamp))
            version_to_draft = None
            # Older versions did not always save a per-note history entry.
            for key, value in c.execute("SELECT key, value FROM app_meta WHERE key GLOB 'mobile_dispatch:*'"):
                for identity, record in json.loads(value).items():
                    timestamp = record.get('time')
                    if record.get('state') != 'written' or (identity, timestamp) in seen_timestamps:
                        continue
                    parsed = self._parse_dispatch_time(timestamp)
                    if parsed is None or parsed.astimezone(BEIJING).date() != target_day:
                        continue
                    draft_id = record.get('draft_id')
                    if not draft_id:
                        if version_to_draft is None:
                            version_to_draft = self._dispatch_key_to_draft(c)
                        draft_id = version_to_draft.get(key)
                    if draft_id:
                        counted.setdefault(identity, set()).add(('draft', draft_id))
                    else:
                        counted.setdefault(identity, set()).add(('legacy', key))
            return {identity: len(items) for identity, items in counted.items()}

        return self.db.submit(read).result()

    def latest_account_publications(self):
        from .qianfan import beijing_time, collected_accounts

        def read(c):
            names = collected_accounts(c)
            notes = c.execute('SELECT account_id,account_name,published_at FROM qianfan_notes').fetchall()
            latest = {}
            for account in get_meta(c, ACCOUNTS, []):
                platform_id = account.get('platform_id')
                nickname = account.get('platform_name')
                dates = []
                for note_account, note_name, published_at in notes:
                    note_name = note_name.strip()
                    known_ids = names.get(note_name, set())
                    id_matches = platform_id and note_account == platform_id
                    if platform_id:
                        name_matches = not note_account and (
                            known_ids == {platform_id} or (not known_ids and nickname == note_name))
                    else:
                        name_matches = nickname == note_name and len(known_ids) <= 1
                    if id_matches or name_matches:
                        dates.append(beijing_time(published_at))
                if dates:
                    latest[account['id']] = max(dates)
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
            conversion = distribution_format(profile, assigned)
            delivery_version = sync_package_version(version, profile, assigned)
            record_key = 'mobile_dispatch:' + delivery_version
            records = get_meta(c, record_key, {})
            results = []
            for account in selected:
                result = dict(name=account['name'], folder=account['folder'], time=now(), draft_id=key)
                cached = records.get(account['id'], {})
                cached_hashes = cached.get('media_hashes') if cached.get('folder') == account['folder'] else None
                try:
                    folder = self._folder(account['folder'])
                    # Recheck canonical paths in case an account folder was replaced by a junction.
                    if folder != Path(account['folder']):
                        raise ValueError('账号目录的实际位置已变化，请重新绑定。')
                    args = (folder, key, snapshot['copy'], files, hashes, delivery_version, product_id)
                    if conversion:
                        target, reused = self._write_note(*args, target_format=conversion, cached_hashes=cached_hashes)
                        result['media_hashes'] = {name: sha(target / name) for name in hashes}
                    else:
                        target, reused = self._write_note(*args)
                    result.update(state='existing' if reused else 'written', path=str(target))
                    times = history.setdefault(account['id'], {})
                    if not reused:
                        times[account['folder']] = result['time']
                    else:
                        original_time = None
                        if cached.get('folder') == account['folder'] and cached.get('state') in ('written', 'existing'):
                            original_time = cached.get('time')
                        if original_time:
                            result['time'] = original_time
                            times.setdefault(account['folder'], original_time)
                        else:
                            result['time'] = times.setdefault(account['folder'], result['time'])
                    if not reused:
                        self._record_qianfan_dispatch(c, key, version, account, product_id, snapshot, result['time'])
                except (OSError, ValueError) as exc:
                    result.update(state='failed', error=str(exc))
                    if conversion and cached_hashes:
                        result['media_hashes'] = cached_hashes
                if result['state'] != 'failed' or cached.get('state') not in ('written', 'existing'):
                    records[account['id']] = result
                results.append(result)
            set_meta(c, record_key, records)
            set_meta(c, 'mobile_last_dispatch:' + key, history)
            return results

        with self.library.lock:
            return self.db.submit(deliver).result()

    @staticmethod
    def _write_note(folder, key, copy, files, hashes, version, product_id, *, target_format=None, cached_hashes=None):
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', copy['title']).strip(' .')[:36] or '笔记'
        target = folder / f'{title}_{key[:8]}_{version[:12]}'
        topics = publication_topics(copy)
        text = '\n\n'.join(part for part in (copy['title'], copy['body'], topics, product_id) if part) + '\n'
        content = text.encode('utf-8-sig')
        text_hash = sha256(content).hexdigest()

        def complete(directory, media_hashes):
            expected = {**media_hashes, '发布文案.txt': text_hash}
            return {file.name for file in directory.iterdir()} == set(expected) and all(
                (directory / name).is_file() and sha(directory / name) == digest
                for name, digest in expected.items()
            )

        known_hashes = cached_hashes if target_format else hashes
        if target.exists() and known_hashes:
            if target.is_dir() and complete(target, known_hashes):
                return target, True
            raise ValueError(f'已有同名目录但内容不完整或已修改，请检查：{target}')
        # Stage beside the account folder on the same disk, outside its sync tree.
        with TemporaryDirectory(prefix='.xhs-dispatch-', dir=folder.parent) as work:
            staged = Path(work) / target.name
            staged.mkdir()
            media_hashes = stage_media(staged, files, hashes, target_format)
            (staged / '发布文案.txt').write_bytes(content)
            if not complete(staged, media_hashes):
                raise ValueError('写入校验失败，请重试。')
            if target.exists():
                if target.is_dir() and complete(target, media_hashes):
                    return target, True
                raise ValueError(f'已有同名目录但内容不完整或已修改，请检查：{target}')
            staged.rename(target)
        return target, False
