"""Durable intervals within one plan and window; manual starts are independent."""
import json
from datetime import datetime, timezone, timedelta


def utcnow():
    return datetime.now(timezone.utc)


def _read(c, key):
    row = c.execute('SELECT value FROM app_meta WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _write(c, key, value):
    c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)',
              (key, json.dumps(value)))


def due(c, plan_id, sequence):
    row = c.execute('SELECT next_due FROM publication_plan_windows WHERE plan_id=? AND sequence=?',
                    (plan_id, sequence)).fetchone()
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def remaining(c, plan_id, sequence, instant):
    until = due(c, plan_id, sequence)
    return max(0, (until - instant).total_seconds()) if until else 0


def require_available(c, instant, *, plan_item_id=None, attempt_id=None):
    if plan_item_id is not None:
        row = c.execute('SELECT plan_id,sequence FROM publication_plan_items WHERE id=?', (plan_item_id,)).fetchone()
    elif attempt_id is not None:
        row = c.execute('SELECT plan_id,sequence FROM publication_plan_items WHERE attempt_id=?', (attempt_id,)).fetchone()
    else:
        return  # A manually started single note has no batch interval.
    if row is None:
        return
    seconds = remaining(c, row[0], row[1], instant)
    if seconds > 0:
        from .publication_state import FillError
        raise FillError(f'同窗发布间隔尚未结束，约 {int(seconds)+1} 秒后可执行。')


def freeze(c, identity, track, draw, plan_item_id=None):
    if plan_item_id:
        bounds = c.execute('''SELECT p.gap_min,p.gap_max FROM publication_plans p
            JOIN publication_plan_items i ON i.plan_id=p.id WHERE i.id=?''', (plan_item_id,)).fetchone()
    else:
        return
    low, high = bounds
    if type(low) is not int or type(high) is not int or not 0 <= low <= high <= 1440:
        raise ValueError('同窗发布间隔设置无效，请重新保存发布偏好。')
    gap = draw(low, high)
    if type(gap) is not int or not low <= gap <= high:
        raise ValueError('同窗间隔抽样值无效。')
    _write(c, 'publication_attempt_gap:' + identity, {'gap': gap})


def persist(c, identity, instant):
    """Call inside submit-intent / receipt transaction, never after settlement."""
    row = c.execute('''SELECT i.id,i.plan_id,i.sequence,p.track_id FROM publication_plan_items i
        JOIN publication_plans p ON p.id=i.plan_id WHERE i.attempt_id=?''', (identity,)).fetchone()
    if row is None:
        return  # Do not create or consult a cross-plan cooldown for single notes.
    policy = _read(c, 'publication_attempt_gap:' + identity)
    if policy is None:
        # Recovery of an attempt created before this protection existed.
        import random
        freeze(c, identity, row[3], random.randint, row[0])
        policy = _read(c, 'publication_attempt_gap:' + identity)
    until = instant + timedelta(minutes=policy['gap'])
    previous = due(c, row[1], row[2])
    if previous and previous > until:
        until = previous
    policy['due'] = until.isoformat()
    _write(c, 'publication_attempt_gap:' + identity, policy)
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
