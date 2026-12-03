import copy
import json
import pytest
from tests.test_production import setup
from xhs_assistant.material_sampling import (
    DEFAULT_RECENT_AVOID, MaterialSampling, KINDS,
    recent_avoid_count, save_recent_avoid_count,
)
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.importers import Candidate
from xhs_assistant.topics import Topics


def populated(setup):
    lib,p,track,other,product,photos=setup
    for i in range(2,5):
        lib.import_items(track,[Candidate('note',f'n{i}',f'标题{i}',f'正文{i} #旧话题[话题]#',topics=f'话题{i}',images=photos[i%3:i%3+1],source_key=f'n{i}',fingerprint='v1')])
    return lib,p,track,product,MaterialSampling(p)


def test_create_modes_and_sources(setup):
    lib,p,track,product,s=populated(setup)
    for mode in ('same','mixed'):
        result=s.create(track,product,'boost',None,4,mode,5)
        assert len(result['keys'])==4 and '已取全部' in ' '.join(result['hints'])
        for key in result['keys']:
            d=p.detail(track,key);c=Copywriting(lib).get(track,key)['current'];sources=json.loads(c['sources'])
            ids=[sources['title'],sources['body'],d['draft']['source_version_id']]
            assert len(set(ids))==(1 if mode=='same' else 3)
            assert c['body']==c['body'].replace('#旧话题[话题]#','')
            assert d['draft']['product_id']==product and len(sources['topics']['items'])==3
    assert Topics(lib).quantity(track)==5


@pytest.mark.parametrize('kind',list(KINDS))
def test_candidate_cancel_and_atomic_adoption(setup,kind):
    lib,p,track,product,s=populated(setup)
    keys=s.create(track,product,'boost',None,2)['keys'];key=keys[0];cw=Copywriting(lib)
    before=cw.get(track,key);detail=p.detail(track,key);other=cw.get(track,keys[1])
    candidate=s.candidate(track,key,kind,2)
    assert cw.get(track,key)==before and p.detail(track,key)==detail
    reroll=s.candidate(track,key,kind,2,candidate)
    s.adopt(track,key,reroll)
    after=cw.get(track,key)['current']
    for field in ('title','body','topics'):
        assert after[field]==reroll['values'].get(field,before['current'][field])
    assert cw.get(track,keys[1])==other
    if 'images' in KINDS[kind]:
        final=p.detail(track,key);old=[x for x in final['slots'] if not x['active']]
        assert len(old)==len(detail['slots'])
        p.set_active(track,key,final['draft']['revision'],old[0]['id'],True)
        assert any(x['id']==old[0]['id'] and x['active'] for x in p.detail(track,key)['slots'])
    else:assert p.detail(track,key)==detail
    with pytest.raises(ValueError,match='过期'):s.adopt(track,key,reroll)


@pytest.mark.parametrize('edit',['text','images'])
def test_stale_candidate_rejected(setup,edit):
    lib,p,track,product,s=populated(setup);key=s.create(track,product,'boost',None,1)['keys'][0]
    c=s.candidate(track,key,'same');cw=Copywriting(lib)
    if edit=='text':cw.save(track,key,c['copy_revision'],{'title':'新编辑'})
    else:
        d=p.detail(track,key);p.set_active(track,key,d['draft']['revision'],d['slots'][0]['id'],False)
    before=(p.detail(track,key),cw.get(track,key))
    with pytest.raises(ValueError,match='过期'):s.adopt(track,key,c)
    assert before==(p.detail(track,key),cw.get(track,key))


def test_adoption_rollback_and_creation_rollback(setup,monkeypatch):
    lib,p,track,product,s=populated(setup);key=s.create(track,product,'boost',None,1)['keys'][0]
    c=s.candidate(track,key,'mixed');before=(p.detail(track,key),Copywriting(lib).get(track,key))
    def fail(*args,**kwargs):raise RuntimeError('injected')
    with monkeypatch.context() as m:
        m.setattr(Copywriting,'update',fail)
        with pytest.raises(RuntimeError):s.adopt(track,key,c)
    assert before==(p.detail(track,key),Copywriting(lib).get(track,key))
    original=p._snapshot;count=0
    def fail_second(*args):
        nonlocal count
        count+=1
        if count==2:raise RuntimeError('injected')
        return original(*args)
    with monkeypatch.context() as m:
        m.setattr(p,'_snapshot',fail_second)
        with pytest.raises(RuntimeError):s.create(track,product,'boost',None,3)
    assert len(p.list_drafts(track))==1
    assert len(s.create(track,product,'boost',None,3)['keys'])==3
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_empty_and_insufficient_sources(setup):
    lib,p,track,other,product,_=setup;s=MaterialSampling(p)
    with pytest.raises(ValueError,match='不同有效来源'):s.create(track,product,'boost',None,1,'mixed')
    empty=lib.save_track('空赛道');product2=lib.save_product(empty,'empty',name='空商品')
    result=s.create(empty,product2,'boost',None,1)
    assert '空白草稿' in ' '.join(result['hints'])
    key=result['keys'][0];assert Copywriting(lib).get(empty,key)['current']['title']==''
    with pytest.raises(ValueError):s.candidate(empty,key,'same')
    key=s.create(track,product,'boost',None,1)['keys'][0]
    c=s.candidate(track,key,'same');assert 'topics' not in c['values']
    assert '保留当前话题' in ' '.join(c['hints'])
    with pytest.raises(ValueError):s.adopt(other,key,c)

def test_topic_only_preserves_body_and_sources_changed_rejected(setup):
    lib,p,track,product,s=populated(setup);key=s.create(track,product,'boost',None,1)['keys'][0]
    cw=Copywriting(lib);row=cw.get(track,key)['current']
    raw='保留正文 #旧话题[话题]#';cw.save(track,key,row['revision'],{'body':raw})
    candidate=s.candidate(track,key,'topics',1);s.adopt(track,key,candidate)
    assert cw.get(track,key)['current']['body']==raw
    candidate=s.candidate(track,key,'title')
    version=lib.query('SELECT * FROM note_versions WHERE id=?',(candidate['sources']['title'],))[0]
    note=lib.query('SELECT * FROM notes WHERE id=?',(version['note_id'],))[0]
    lib.save_note(track,note['id'],version['id'],'来源已更新','新正文',version['topics'],version['link'])
    with pytest.raises(ValueError,match='来源已变化'):s.adopt(track,key,candidate)


def test_creation_long_title_and_preferences_rollback(setup,monkeypatch):
    lib,p,track,_,product,photos=setup;s=MaterialSampling(p)
    note=lib.list_notes(track)[0];v=lib.note_versions(note['id'])[0]
    lib.save_note(track,note['id'],v['id'],'很长的标题'*10,'正文',v['topics'],v['link'])
    result=s.create(track,product,'boost',None,1,'same',7)
    assert len(Copywriting(lib).get(track,result['keys'][0])['current']['title'])>20
    original=p._snapshot
    def fail(*args):raise OSError('disk')
    with monkeypatch.context() as m:
        m.setattr(p,'_snapshot',fail)
        with pytest.raises(OSError):s.create(track,product,'boost',None,2,'same',12)
    assert Topics(lib).quantity(track)==7


def test_recent_avoid_dedupes_ten_drafts_falls_back_gracefully_and_persists_setting(setup):
    lib,p,track,_,product,photos=setup;s=MaterialSampling(p)
    assert recent_avoid_count(lib) == DEFAULT_RECENT_AVOID == 10
    for i in range(2, 16):
        lib.import_items(track,[Candidate('note',f'n{i}',f'标题{i}',f'正文{i}',topics=f'话题{i}',
            images=photos[i%3:i%3+1],source_key=f'n{i}',fingerprint='v1')])
    # Batch of 10 in same mode must use 10 distinct reference notes.
    same_keys = s.create(track, product, 'boost', None, 10, 'same', 3)['keys']
    same_versions = [p.detail(track, k)['draft']['source_version_id'] for k in same_keys]
    assert len(set(same_versions)) == 10
    # Batch of 10 in mixed mode must keep title, body and images each distinct across all 10 drafts.
    mixed_keys = s.create(track, product, 'boost', None, 10, 'mixed', 3)['keys']
    title_v, body_v, img_v = [], [], []
    for k in mixed_keys:
        c = Copywriting(lib).get(track, k)['current']
        src = json.loads(c['sources'])
        title_v.append(src['title']); body_v.append(src['body'])
        img_v.append(p.detail(track, k)['draft']['source_version_id'])
    assert len(set(title_v)) == 10 and len(set(body_v)) == 10 and len(set(img_v)) == 10
    # Small track with fewer notes than avoid window falls back without error.
    small = lib.save_track('小赛道'); small_p = lib.save_product(small, 'sp1', name='小商品')
    for i in range(4):
        lib.import_items(small,[Candidate('note',f's{i}',f'小标题{i}',f'小正文{i}',topics=f'小话题{i}',
            images=photos[i%3:i%3+1],source_key=f's{i}',fingerprint='v1')])
    small_keys = s.create(small, small_p, 'boost', None, 8, 'same', 2)['keys']
    assert len(small_keys) == 8
    first_four = [p.detail(small, k)['draft']['source_version_id'] for k in small_keys[:4]]
    next_four = [p.detail(small, k)['draft']['source_version_id'] for k in small_keys[4:]]
    assert len(set(first_four)) == 4 and len(set(next_four)) == 4
    # Setting can be configured to 0 or custom values and rejects out-of-range inputs.
    assert save_recent_avoid_count(lib, 0) == 0 and recent_avoid_count(lib) == 0
    assert save_recent_avoid_count(lib, 15) == 15 and recent_avoid_count(lib) == 15
    with pytest.raises(ValueError): save_recent_avoid_count(lib, -1)
    with pytest.raises(ValueError): save_recent_avoid_count(lib, 101)
