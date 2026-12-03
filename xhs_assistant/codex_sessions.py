"""Persisted CLI conversations, including the two lanes for a Beijing workday."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

KEY='codex_shared_sessions_v1'
LIMIT=5
DAILY_LIMIT=2


class SessionDeferred(ValueError):
    pass


def workday():
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def load(c):
    row=c.execute('SELECT value FROM app_meta WHERE key=?',(KEY,)).fetchone()
    state=json.loads(row[0]) if row else {'groups':[]}
    if not isinstance(state,dict) or not isinstance(state.get('groups'),list):
        raise ValueError('共用会话记录损坏，请检查资料备份。')
    return state


def save(c,state):
    c.execute('INSERT INTO app_meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
              (KEY,json.dumps(state,ensure_ascii=False)))


def profile(payload,config):
    from .content_policies import COPY_POLICY,IMAGE_POLICY,TOPIC_POLICY,creative_policy_fingerprint_data
    from .codex_runtime import _IMAGE_ROUND_FLOW
    raw=dict(version=2,model=config['model'],effort=config['effort'],cli=config.get('codex',''),
             manual=payload.get('manual',False),copy_policy=COPY_POLICY,image_policy=IMAGE_POLICY,topic_policy=TOPIC_POLICY,
             creative_policy=creative_policy_fingerprint_data(),image_round_flow=_IMAGE_ROUND_FLOW)
    return hashlib.sha256(json.dumps(raw,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def find(state,batch):
    return next((g for g in state['groups'] if batch in g['batches']),None)


def prior_group(state, batch, fingerprint):
    return next((g for g in reversed(state['groups']) if g['profile']==fingerprint
                 and batch['draft_id'] in g['drafts'] and (g['session_id'] or g.get('day'))), None)


def bind(group, batch):
    if batch['draft_id'] not in group['drafts']:
        group['drafts'].append(batch['draft_id'])
    group['batches'][batch['id']]=batch['draft_id']


def assign_daily(state, entries, day, loads=None):
    """Balance new notes by image count while preserving all established bindings."""
    loads=dict(loads or {})
    for batch, fingerprint, weight in sorted(entries, key=lambda entry: -entry[2]):
        group=find(state,batch['id']) or prior_group(state,batch,fingerprint)
        if not group and batch['session_id']:
            continue
        if not group:
            today=[g for g in state['groups'] if g.get('day')==day]
            compatible=[g for g in today if g['profile']==fingerprint]
            group=min(compatible,key=lambda g:loads.get(g['id'],0),default=None)
            if len(today)<DAILY_LIMIT and (not group or loads.get(group['id'],0)>0):
                group=dict(id=uuid4().hex, profile=fingerprint, session_id=None, seeded=False,
                           drafts=[], batches={}, day=day)
                state['groups'].append(group)
        if group and group['profile']==fingerprint:
            bind(group,batch)
            loads[group['id']]=loads.get(group['id'],0)+weight


def lane_key(c, batch):
    group=find(load(c),batch['id'])
    return group['id'] if group else batch['session_id'] or batch['id']


def reserve(c,batch,payload,config,daily_day=None):
    """Bind inside the transaction which reserves the running round."""
    state=load(c);group=find(state,batch['id']);fingerprint=profile(payload,config)
    if not group and not batch['session_id'] and daily_day:
        assign_daily(state,[(batch,fingerprint,1)],daily_day)
        group=find(state,batch['id'])
        if not group:
            raise SessionDeferred('当天的两个会话与当前设置不兼容，请在下一制作日继续。')
    if group:
        if group['profile']!=fingerprint:
            raise ValueError('模型或共用改写要求已变化，请重新准备 Codex 任务包后继续。')
    elif batch['session_id']:
        return # Legacy conversations retain their original IDs and behavior.
    else:
        # Re-preparing the same draft consumes no extra slot, including in a full group.
        group=prior_group(state,batch,fingerprint)
        if not group:
            latest=state['groups'][-1] if state['groups'] else None
            if latest and not latest.get('day') and latest['profile']==fingerprint and latest['session_id'] and len(latest['drafts'])<LIMIT:
                group=latest
        if not group:
            group=dict(id=uuid4().hex,profile=fingerprint,session_id=None,seeded=False,drafts=[],batches={})
            state['groups'].append(group)
        bind(group,batch)
    if batch['session_id'] and batch['session_id']!=group['session_id']:
        raise ValueError('共用会话与任务包身份不匹配。')
    launch_day=None
    if (group.get('day') or daily_day) and not group['session_id']:
        launch_day=workday()
        launches=state.setdefault('launches',{})
        if launches.get(launch_day,0)>=DAILY_LIMIT:
            raise SessionDeferred('今天的新开会话名额已用完，请在下一制作日继续。')
        launches[launch_day]=launches.get(launch_day,0)+1
    c.execute('UPDATE codex_batches SET session_id=? WHERE id=?',(group['session_id'],batch['id']))
    save(c,state)
    return launch_day


def record_session(c,batch,session):
    state=load(c);group=find(state,batch)
    if group:
        if group['session_id'] and group['session_id']!=session:raise ValueError('共用会话身份不匹配。')
        if any(other is not group and other['session_id']==session for other in state['groups']):
            raise ValueError('Codex 返回了另一组的会话身份。')
        existing=c.execute('SELECT id FROM codex_batches WHERE session_id=?',(session,))
        if any(row[0] not in group['batches'] for row in existing):
            raise ValueError('Codex 返回了另一任务的会话身份。')
        group['session_id']=session;save(c,state)


def release_unused(c, batches, launch_day=None):
    state=load(c)
    changed=False
    if launch_day and state.get('launches', {}).get(launch_day, 0):
        changed=True
        remaining=state['launches'][launch_day]-1
        if remaining:
            state['launches'][launch_day]=remaining
        else:
            del state['launches'][launch_day]
    for key in batches:
        group=find(state,key)
        if not group or not group.get('day'):
            continue
        draft=group['batches'][key]
        keys=[batch for batch, owner in group['batches'].items() if owner==draft]
        if any(c.execute("""SELECT 1 FROM codex_rounds WHERE batch_id=?
                            AND (state NOT IN ('failed','stopped') OR COALESCE(json_extract(result,'$.process_started'),1)!=0)""",
                         (batch,)).fetchone() for batch in keys):
            continue
        changed=True
        for batch in keys:
            del group['batches'][batch]
        group['drafts'].remove(draft)
        if not group['batches'] and not group['session_id']:
            state['groups'].remove(group)
    if changed:
        save(c,state)


def mark_seeded(c,batch):
    state=load(c);group=find(state,batch)
    if group:
        group['seeded']=True;save(c,state)


def info(c,batch):
    group=find(load(c),batch)
    if not group:return dict(legacy=True,include_rules=True)
    draft=group['batches'][batch]
    return dict(legacy=False,group_id=group['id'],session_id=group['session_id'],
                position=group['drafts'].index(draft)+1,count=len(group['drafts']),limit=None if group.get('day') else LIMIT,
                include_rules=not group['seeded'])
