"""Host and isolation tests only. These do not validate operator webpage behavior."""
import ast
import json
from copy import deepcopy
from pathlib import Path
from threading import Event

import pytest
from test_image_processing import scene
from test_caopanshou_publication import ready
from xhs_assistant.publication import Publication
from xhs_assistant.publication_plans import PublicationPlans
from xhs_assistant.publication_scheduler import PublicationScheduler
from xhs_assistant.publication_settings import save_config, load_config
from xhs_assistant.caopanshou_publication import task_fields, CaopanshouPublisher, bind_window
from xhs_assistant.publication_simulation import SIMULATED_ACCOUNT, SimulatedPublisher, plan_account
from xhs_assistant.caopanshou_core import EvidenceMissing


def test_setting_default_and_old_config_is_not_read(tmp_path):
    (tmp_path/'vl-publish-settings.json').write_text('{invalid old config', encoding='utf-8')
    assert load_config(tmp_path) == {'bind_product': True, 'after_publish_window': 'keep', 'browser_layout': 'tile'}
    save_config(tmp_path, {'bind_product': False})
    assert load_config(tmp_path) == {'bind_product': False, 'after_publish_window': 'keep', 'browser_layout': 'tile'}
    with pytest.raises(ValueError):
        save_config(tmp_path, {'bind_product': 'false'})
    assert load_config(tmp_path) == {'bind_product': False, 'after_publish_window': 'keep', 'browser_layout': 'tile'}


def test_single_option_frozen_and_product_metadata_preserved(scene):
    ready(scene); lib=scene[1]; service=Publication(lib)
    save_config(lib.root, {'bind_product': False})
    attempt=service.prepare(scene[4], scene[5], SIMULATED_ACCOUNT)
    product=deepcopy(attempt['snapshot']['product'])
    save_config(lib.root, {'bind_product': True})
    job=task_fields(attempt['snapshot'], service.files(attempt['snapshot']))
    assert not job.bind_product and job.product_id is None
    assert attempt['snapshot']['product']==product and service.unchanged(attempt['snapshot'])
    service.run(attempt, SimulatedPublisher(), Event())
    evidence=json.loads(lib.query('SELECT evidence FROM publication_records')[0]['evidence'])
    assert evidence['publication_options']=={'bind_product': False}
    from xhs_assistant.publication_history import PublicationHistory
    record=PublicationHistory(lib).list(scene[4], include_simulated=True)[0]
    assert record['product_id']=='' and record['product_name']=='不挂商品'


def test_plan_freezes_option_for_all_items_and_restart(scene):
    keys=ready(scene, 2); lib=scene[1]; plans=PublicationPlans(lib); track=scene[4]
    save_config(lib.root, {'bind_product': False})
    pid=plans.save(plans.preview(track, keys, {1:2}, 0, 0), simulation=True)
    save_config(lib.root, {'bind_product': True})
    plans=PublicationPlans(lib)
    assert all(not i['snapshot']['publication_options']['bind_product'] for i in plans.get(track,pid)['items'])
    jobs=[]
    class Adapter(SimulatedPublisher):
        def execute(self, job, *args, **kwargs):
            jobs.append(job)
            return super().execute(job,*args,**kwargs)
    scheduler=PublicationScheduler(lib,track,pid,{1:plan_account(1)},lambda attempt:Adapter(plan_account(1)))
    scheduler.start(1);scheduler.run()
    assert len(jobs)==2 and all(j.product_id is None for j in jobs)
    assert plans.get(track,pid)['state']=='completed'


def test_option_change_requires_fresh_preview(scene):
    keys=ready(scene); plans=PublicationPlans(scene[1])
    preview=plans.preview(scene[4],keys,{1:1},0,0)
    save_config(scene[1].root, {'bind_product': False})
    with pytest.raises(ValueError,match='预览'):
        plans.save(preview,simulation=True)
    assert not plans.list(scene[4])


def test_legacy_plan_cannot_guess_binding_option(scene):
    keys=ready(scene);lib=scene[1];plans=PublicationPlans(lib)
    pid=plans.save(plans.preview(scene[4],keys,{1:1},0,0),simulation=True)
    item=plans.get(scene[4],pid)['items'][0];item['snapshot'].pop('publication_options')
    lib.db.submit(lambda c:c.execute('UPDATE publication_plan_items SET snapshot=? WHERE id=?',
                                    (json.dumps(item['snapshot']),item['id']))).result()
    scheduler=PublicationScheduler(lib,scene[4],pid,{1:plan_account(1)},lambda a:pytest.fail('must not dispatch'))
    with pytest.raises(ValueError,match='旧计划'):
        scheduler.start(1)
    assert not lib.query('SELECT * FROM publication_execution_owner')


@pytest.mark.parametrize('bind', [True,False])
def test_optional_product_is_controlled_by_frozen_option(scene,bind):
    ready(scene);service=Publication(scene[1]);attempt=service.prepare(scene[4],scene[5],SIMULATED_ACCOUNT)
    snapshot=deepcopy(attempt['snapshot']);snapshot['publication_options']={'bind_product':bind}
    job=task_fields(snapshot,service.files(snapshot))
    assert job.product_id==(snapshot['product']['external_id'] if bind else None)
    snapshot['product']['external_id']=''
    if bind:
        with pytest.raises(ValueError,match='商品 ID'):task_fields(snapshot,service.files(snapshot))
    else:
        assert task_fields(snapshot,service.files(snapshot)).product_id is None


def test_real_entry_blocked_without_network_or_submit(scene,monkeypatch):
    # Remaining evidence must still fail closed, even in the enabled release.
    monkeypatch.setattr('xhs_assistant.caopanshou_core.readiness.MISSING_EVIDENCE',('test-gap',))
    ready(scene);lib=scene[1];account={**SIMULATED_ACCOUNT,'simulation':False}
    service=Publication(lib);attempt=service.prepare(scene[4],scene[5],account)
    import requests
    monkeypatch.setattr(requests.Session,'request',lambda *a,**k:pytest.fail('network attempted'))
    with pytest.raises(EvidenceMissing,match='test-gap'):bind_window(1)
    service.run(attempt,CaopanshouPublisher(account,lib.root),Event())
    record=lib.query('SELECT * FROM publication_records')[0];evidence=json.loads(record['evidence'])
    assert record['state']=='failed' and evidence['failure_scope']=='system'
    assert not evidence['attempted'] and not evidence['success_page']
    assert evidence['raw']['error_type']=='evidence_missing'
    assert Path(evidence['logs']).is_file()
    assert 'test-gap' in Path(evidence['logs']).read_text('utf-8')


def test_retired_engine_and_host_browser_imports_absent():
    root=Path(__file__).resolve().parents[1]
    assert not list((root/'xhs_assistant/vl_core').glob('*.py'))
    assert not (root/'xhs_assistant/vl_publication.py').exists()
    assert not (root/'xhs_assistant/vl_simulation.py').exists()
    for name in ('publication','publication_state','publication_scheduler','publication_plans',
                 'publication_contracts','caopanshou_publication','publication_simulation'):
        source=(root/f'xhs_assistant/{name}.py').read_text('utf-8')
        tree=ast.parse(source)
        for node in ast.walk(tree):
            modules=[n.name for n in node.names] if isinstance(node,ast.Import) else [node.module or ''] if isinstance(node,ast.ImportFrom) else []
            assert not any(m.split('.')[0] in ('DrissionPage','playwright','selenium','requests','websocket') for m in modules), name
        assert 'run_js(' not in source and 'Input.insertText' not in source
    for path in (root/'xhs_assistant').rglob('*.py'):
        assert 'vl_core' not in path.read_text('utf-8'), path


def test_plan_binding_survives_full_backup(scene,tmp_path):
    from xhs_assistant.library import Library
    from xhs_assistant.storage import Runtime
    keys=ready(scene);lib=scene[1];plans=PublicationPlans(lib)
    save_config(lib.root,{'bind_product':False})
    pid=plans.save(plans.preview(scene[4],keys,{1:1},0,0),simulation=True)
    archive=tmp_path/'backup.zip';lib.backup(archive)
    Library.restore(archive,tmp_path/'restored')
    runtime=Runtime(tmp_path/'restored')
    try:
        restored=PublicationPlans(Library(runtime)).get(scene[4],pid)
        assert restored['items'][0]['snapshot']['publication_options']=={'bind_product':False}
    finally:runtime.close()
