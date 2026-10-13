"""Durable same-window intervals shared by single notes and all plans.

Only local database state; keys separate browser endpoints, profiles and modes.
"""
import hashlib
import json
from datetime import datetime, timezone, timedelta


def utcnow():
    return datetime.now(timezone.utc)


def _key(account):
    identity = [account['base_url'], account['profile_id'], bool(account.get('simulation'))]
    return 'publication_cooldown:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _read(c, key):
    row = c.execute('SELECT value FROM app_meta WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _write(c, key, value):
    c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)',
              (key, json.dumps(value)))


def due(c, account):
    saved = _read(c, _key(account))
    dates = [datetime.fromisoformat(saved['due'])] if saved else []
    # Preserve already-scheduled intervals from older versions on first use.
    if account['base_url'] == 'http://127.0.0.1:54345':
        for (value,) in c.execute('''SELECT w.next_due FROM publication_plan_windows w
            JOIN publication_plans p ON p.id=w.plan_id WHERE w.profile_id=?
            AND p.simulation=? AND w.next_due!='' ''',
            (account['profile_id'], int(bool(account.get('simulation'))))):
            dates.append(datetime.fromisoformat(value))
    return max(dates) if dates else None


def remaining(c, account, instant):
    until = due(c, account)
    return max(0, (until - instant).total_seconds()) if until else 0


def require_available(c, account, instant):
    seconds = remaining(c, account, instant)
    if seconds > 0:
        from .publication_state import FillError
        raise FillError(f'同窗发布间隔尚未结束，约 {int(seconds)+1} 秒后可执行。')


def freeze(c, identity, track, draw, plan_item_id=None):
    if plan_item_id:
        bounds = c.execute('''SELECT p.gap_min,p.gap_max FROM publication_plans p
            JOIN publication_plan_items i ON i.plan_id=p.id WHERE i.id=?''', (plan_item_id,)).fetchone()
    else:
        pref = _read(c, 'publication_preferences:' + track) or {}
        bounds = (pref.get('gap_min', 0), pref.get('gap_max', 0))
    low, high = bounds
    if type(low) is not int or type(high) is not int or not 0 <= low <= high <= 1440:
        raise ValueError('同窗发布间隔设置无效，请重新保存发布偏好。')
    gap = draw(low, high)
    if type(gap) is not int or not low <= gap <= high:
        raise ValueError('同窗间隔抽样值无效。')
    _write(c, 'publication_attempt_gap:' + identity, {'gap': gap})


def persist(c, identity, account, instant):
    """Call inside submit-intent / receipt transaction, never after settlement."""
    policy = _read(c, 'publication_attempt_gap:' + identity)
    if policy is None:
        # Recovery of an attempt created before this protection existed.
        import random
        row = c.execute('''SELECT i.id,p.track_id FROM publication_plan_items i
            JOIN publication_plans p ON p.id=i.plan_id WHERE i.attempt_id=?''', (identity,)).fetchone()
        if row:
            freeze(c, identity, row[1], random.randint, row[0])
            policy = _read(c, 'publication_attempt_gap:' + identity)
        else:
            policy = {'gap': 0}
    until = instant + timedelta(minutes=policy['gap'])
    previous = due(c, account)
    if previous and previous > until:
        until = previous
    policy['due'] = until.isoformat()
    _write(c, 'publication_attempt_gap:' + identity, policy)
    _write(c, _key(account), policy)
    sync_plan(c, identity, policy)
    return policy


def sync_plan(c, identity, policy=None):
    policy = policy or _read(c, 'publication_attempt_gap:' + identity)
    if policy and policy.get('due'):
        c.execute('''UPDATE publication_plan_windows SET next_due=?,drawn_gap=?
            WHERE (plan_id,sequence) IN (SELECT plan_id,sequence FROM publication_plan_items
            WHERE attempt_id=?)''', (policy['due'], policy['gap'], identity))
        return True
    return False
