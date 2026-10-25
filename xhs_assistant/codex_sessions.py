"""Five distinct drafts per persisted CLI conversation, independent of task packages."""
import hashlib
import json
from uuid import uuid4

KEY='codex_shared_sessions_v1'
LIMIT=5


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
    from .content_policies import IMAGE_POLICY,TOPIC_POLICY
    raw=dict(version=1,model=config['model'],effort=config['effort'],cli=config.get('codex',''),
             prompts=payload['prompts'],manual=payload.get('manual',False),image_policy=IMAGE_POLICY,topic_policy=TOPIC_POLICY)
    return hashlib.sha256(json.dumps(raw,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def find(state,batch):
    return next((g for g in state['groups'] if batch in g['batches']),None)


def reserve(c,batch,payload,config):
    """Called within start_round's transaction, after the global single-run gate."""
    state=load(c);group=find(state,batch['id']);fingerprint=profile(payload,config)
    if group:
        if group['profile']!=fingerprint:
            raise ValueError('模型或共用改写要求已变化，请重新准备 Codex 任务包后继续。')
    elif batch['session_id']:
        return # Legacy conversations retain their original IDs and behavior.
    else:
        # Re-preparing the same draft consumes no extra slot, including in a full group.
        group=next((g for g in reversed(state['groups']) if g['profile']==fingerprint
                    and batch['draft_id'] in g['drafts'] and g['session_id']),None)
        if not group:
            latest=state['groups'][-1] if state['groups'] else None
            if latest and latest['profile']==fingerprint and latest['session_id'] and len(latest['drafts'])<LIMIT:
                group=latest
        if not group:
            group=dict(id=uuid4().hex,profile=fingerprint,session_id=None,seeded=False,drafts=[],batches={})
            state['groups'].append(group)
        if batch['draft_id'] not in group['drafts']:group['drafts'].append(batch['draft_id'])
        group['batches'][batch['id']]=batch['draft_id']
    if batch['session_id'] and batch['session_id']!=group['session_id']:
        raise ValueError('共用会话与任务包身份不匹配。')
    c.execute('UPDATE codex_batches SET session_id=? WHERE id=?',(group['session_id'],batch['id']))
    save(c,state)


def record_session(c,batch,session):
    state=load(c);group=find(state,batch)
    if group:
        if group['session_id'] and group['session_id']!=session:raise ValueError('共用会话身份不匹配。')
        group['session_id']=session;save(c,state)


def mark_seeded(c,batch):
    state=load(c);group=find(state,batch)
    if group:
        group['seeded']=True;save(c,state)


def info(c,batch):
    group=find(load(c),batch)
    if not group:return dict(legacy=True,include_rules=True)
    draft=group['batches'][batch]
    return dict(legacy=False,group_id=group['id'],session_id=group['session_id'],
                position=group['drafts'].index(draft)+1,count=len(group['drafts']),limit=LIMIT,
                include_rules=not group['seeded'])
