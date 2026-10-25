"""Every new/redo round uses the immutable original, including old AI-based packs."""
import json,shutil
import pytest
from test_codex_formal import sample,fake,wait
from xhs_assistant.codex_jobs import CodexJobs
from xhs_assistant.codex_runtime import CodexRuntime,settings,prompt
from xhs_assistant.library import sha,encode
from xhs_assistant.storage import write_json
from xhs_assistant.importers import ImageInput


def test_reprepare_after_adoption_and_old_ai_based_package_use_initial_original(sample,tmp_path):
    _,lib,t,key=sample;jobs=CodexJobs(lib);detail=jobs.production.detail(t,key);slot=detail['slots'][0]
    initial=slot['path'];initial_sha=sha(initial)
    batch=jobs.prepare(t,key,settings(lib));jobs.adopt_copy(batch['id'])
    override,generated=fake(tmp_path,'variant');runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    runner.start(batch['id'],'image',slot=slot['id']);wait(runner);jobs.adopt_images(batch['id'])
    adopted=jobs.production.detail(t,key)['slots'][0]['path'];assert sha(adopted)!=initial_sha
    fresh=jobs.prepare(t,key,settings(lib));root=jobs.directory(fresh['id'])
    request=json.loads(fresh['request']);target=request['targets'][0]
    assert sha(root/target['path'])==initial_sha and target['edit_base']=='initial_original'
    # Emulate a previous version's immutable package, prepared from an adopted AI image.
    legacy=root/'input/legacy-ai.png';shutil.copyfile(adopted,legacy)
    request['targets'][0]=dict(slot_id=slot['id'],position=1,path='input/legacy-ai.png',sha256=sha(legacy),source_version='legacy-adopted')
    write_json(root/'request.json',request)
    lib.db.submit(lambda c:c.execute('UPDATE codex_batches SET request=?,request_sha=? WHERE id=?',(encode(request),sha(root/'request.json'),fresh['id']))).result()
    package_bytes=(root/'request.json').read_bytes();legacy_sha=sha(legacy)
    fresh_runtime=tmp_path/'fresh-runtime';fresh_runtime.mkdir()
    runner.override,runner.generated_root=fake(fresh_runtime,'variant')
    runner.start(fresh['id'],'image',slot=slot['id']);wait(runner)
    record=jobs.rounds(fresh['id'])[0];payload=json.loads(record['request'])
    assert record['state']=='succeeded' and payload['target']['sha256']==initial_sha,record['error']
    assert payload['target']['path']!='input/legacy-ai.png' and payload['target']['source_version'] is None
    assert payload['wearing_layout_policy']=='reference_priority'
    assert (root/'request.json').read_bytes()==package_bytes and sha(legacy)==legacy_sha and sha(initial)==initial_sha
    previous=payload['target'];runner.start(fresh['id'],'image',slot=slot['id'],feedback='改佩戴位置');wait(runner)
    second=json.loads(jobs.rounds(fresh['id'])[-1]['request'])
    assert second['target']==previous # Same original, never the prior generated file.
    assert '不在先前 AI 成品上累计修改' in prompt(second,root)


def test_imported_slot_uses_first_user_input_and_missing_original_never_falls_back_to_ai(sample,tmp_path):
    from PIL import Image
    _,lib,t,key=sample;jobs=CodexJobs(lib);p=jobs.production
    first=tmp_path/'first-import.png';second=tmp_path/'later-import.png'
    Image.new('RGB',(50,80),'green').save(first);Image.new('RGB',(50,80),'yellow').save(second)
    detail=p.detail(t,key);p.import_images(t,key,detail['draft']['revision'],[ImageInput(str(first))])
    detail=p.detail(t,key);slot=next(s for s in detail['slots'] if s['source_asset_id'] is None)
    p.import_images(t,key,detail['draft']['revision'],[ImageInput(str(second))],[slot['id']])
    slot=next(s for s in p.detail(t,key)['slots'] if s['id']==slot['id'])
    path,origin=p.original_image(slot)
    assert sha(path)==sha(first) and sha(path)!=sha(slot['path']) and origin['origin_kind']=='first_user_import'
    with pytest.raises(ValueError,match='最初的原图'):
        p.original_image(dict(source_asset_id=None,versions=[dict(origin='Codex AI 成品')]))


def test_reference_authorized_count_change_is_not_reported_as_missing_jewelry(sample,tmp_path):
    _,lib,t,key=sample;jobs=CodexJobs(lib);batch=jobs.prepare(t,key,settings(lib));jobs.adopt_copy(batch['id'])
    override,generated=fake(tmp_path,'reference_layout');runner=CodexRuntime(lib,command_override=override,generated_root=generated)
    slot=jobs.production.detail(t,key)['slots'][0]['id'];runner.start(batch['id'],'image',slot=slot);wait(runner)
    review=jobs.images(batch['id'])[0]['image_review']
    assert review['target_count']==6 and review['expected_count']==review['result_count']==1
    assert review['state']=='ready'
    record=jobs.rounds(batch['id'])[0];sent=(jobs.directory(batch['id'])/'rounds/0001-image/prompt.txt').read_text(encoding='utf-8')
    assert '移除其余旧耳饰' in sent and '没有毫米数本身不是停止理由' in sent
    assert json.loads(record['request'])['target']['edit_base']=='initial_original'
