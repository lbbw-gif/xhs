"""Stable slots and the full host-to-lifecycle path, with no real Bit API."""
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest

from xhs_assistant.caopanshou_core.desktop_layout import (
    WindowLayoutPlan, grid_layouts, layout_from_measurements)
from xhs_assistant.caopanshou_core.lifecycle import WindowLifecycle
from xhs_assistant.caopanshou_core import entry, runtime
from xhs_assistant.caopanshou_publication import CaopanshouBatch, CaopanshouPublisher
from xhs_assistant.publication_contracts import FillTestScope
from xhs_assistant.publication_settings import load_config, save_config, freeze_options
from test_caopanshou_pipeline import FakePage, job, setup_core
from test_caopanshou_browser_flow import browser_flow
from test_image_processing import scene
from test_caopanshou_publication import ready


def workspace(scale=1):
    return layout_from_measurements(raw_width=2560,raw_height=int(1440*scale),
                                   screen_height=1440,work_area=(-51,23,2508,1422))


def account(sequence):
    return dict(sequence=sequence,profile_id=f'id-{sequence}',identity_mode='window',
                base_url='http://127.0.0.1:54345')


@pytest.mark.parametrize('count,columns,rows',[(1,1,1),(2,2,1),(3,2,2),(4,2,2),(5,3,2),(9,3,3),(10,4,3)])
@pytest.mark.parametrize('scale',[1,1.25,1.5])
def test_grid_is_in_bounds_non_overlapping_and_preserves_origin_and_scale(count,columns,rows,scale):
    source=workspace(scale);slots=grid_layouts(source,range(1,count+1))
    assert slots[1].location==source.location
    rects=[]
    for sequence,slot in slots.items():
        x,y=slot.location;w,h=slot.size
        assert slot.geometry is source.geometry and slot.geometry.ratio==scale
        assert w in (source.size[0]//columns,source.size[0]//columns+1)
        assert h in (source.size[1]//rows,source.size[1]//rows+1)
        assert x>=-51 and y>=23 and x+w<=2508 and y+h<=1422
        for ax,ay,aw,ah in rects:
            assert x+w<=ax or ax+aw<=x or y+h<=ay or ay+ah<=y
        rects.append((x,y,w,h))


def test_slots_are_lazy_fixed_and_keep_never_measures():
    measure=Mock(return_value=workspace())
    plan=WindowLayoutPlan([4,1,3,2],'tile',measure=measure)
    measure.assert_not_called()
    first=plan.get(3);assert first==plan.get(3)
    assert plan.get(4).location[0]>first.location[0]
    measure.assert_called_once()
    keep=WindowLayoutPlan([3,4],'keep',measure=Mock(side_effect=AssertionError('must not measure')))
    assert keep.get(4) is None
    with pytest.raises(ValueError):plan.get(9)


@pytest.mark.parametrize('sequences,mode',[([], 'tile'),([1,1],'tile'),([0],'tile'),([True],'tile'),([1],'bad')])
def test_invalid_layout_rejected_without_effects(sequences,mode):
    with pytest.raises(ValueError):WindowLayoutPlan(sequences,mode)


def test_old_and_partial_settings_preserve_the_other_choices(tmp_path):
    path=tmp_path/'caopanshou-publish-settings.json'
    path.write_text('{"bind_product":false,"after_publish_window":"minimize"}')
    original=path.read_bytes()
    assert load_config(tmp_path)['browser_layout']=='tile' and path.read_bytes()==original
    save_config(tmp_path,{'bind_product':False,'browser_layout':'keep'})
    assert load_config(tmp_path)['after_publish_window']=='minimize'
    save_config(tmp_path,{'bind_product':True})
    assert load_config(tmp_path)==dict(bind_product=True,after_publish_window='minimize',browser_layout='keep')
    assert freeze_options(tmp_path,{})=={'bind_product':True}
    with pytest.raises(ValueError):save_config(tmp_path,dict(bind_product=True,browser_layout='invalid'))
    assert load_config(tmp_path)['browser_layout']=='keep'


@pytest.mark.parametrize('scale',[1,1.25,1.5])
def test_lifecycle_converts_tile_using_actual_ratio_and_keep_skips_window_mutation(scale):
    page=FakePage();layout=grid_layouts(workspace(scale),[1,2])[2]
    lifecycle=WindowLifecycle(lookup=lambda _: 'id-2',connect=lambda profile,args:page,
        geometry=layout.geometry,size=layout.size,location=layout.location,warning=lambda _:None)
    lifecycle.acquire(replace(job(),sequence=2,profile_id='id-2'))
    assert ('size',tuple(int(v*scale/1.5) for v in layout.size)) in page.calls
    assert ('location',tuple(int(v*scale/1.5) for v in layout.location)) in page.calls
    page=FakePage();arguments=[]
    def connect(profile,args):arguments.append(args);return page
    lifecycle=WindowLifecycle(lookup=lambda _: 'id-1',connect=connect,geometry=None,size=None,
                             location=None,warning=lambda _:None,arrange_window=False)
    page.new_tab=Mock(side_effect=AssertionError('keep must not create a tab'))
    lifecycle.acquire(replace(job(),sequence=1,profile_id='id-1'))
    assert arguments==[[]] and ('activate',) in page.calls
    assert not any(call[0] in ('size','location') for call in page.calls)


def test_batch_freezes_settings_and_all_original_slots_without_measuring(tmp_path,monkeypatch):
    measure=Mock(side_effect=AssertionError('no desktop measurement before execution'))
    monkeypatch.setattr('xhs_assistant.caopanshou_core.desktop_layout.measure_layout',measure)
    save_config(tmp_path,dict(bind_product=True,browser_layout='tile'))
    batch=CaopanshouBatch({2:account(2)},tmp_path,layout_sequences=[1,2])
    save_config(tmp_path,dict(bind_product=True,browser_layout='keep'))
    publisher=batch.publisher(account(2))
    assert publisher.window_layouts is batch.window_layouts
    assert publisher.window_layouts.mode=='tile' and publisher.window_layouts.sequences==(1,2)
    assert CaopanshouBatch({2:account(2)},tmp_path).window_layouts.mode=='keep'
    measure.assert_not_called()


def test_publisher_entry_and_runtime_receive_the_same_layout_plan(tmp_path,monkeypatch):
    plan=WindowLayoutPlan([1,2],'tile',measure=lambda:workspace())
    publisher=CaopanshouPublisher(account(2),tmp_path,window_layouts=plan)
    core,_,_=setup_core();build=Mock(return_value=(core,Mock()))
    monkeypatch.setattr(runtime,'create_runtime',build)
    j=replace(job(),sequence=2,profile_id='id-2')
    publisher.execute(j,Event(),lambda _:None,'full-path',fill_only=True)
    assert build.call_args.kwargs['window_layouts'] is plan
    assert build.call_args.kwargs['job'].sequence==2


@pytest.mark.parametrize('mode',['tile','keep'])
def test_runtime_resolves_slots_only_after_scope_gate_and_passes_to_lifecycle(tmp_path,monkeypatch,mode):
    from xhs_assistant.caopanshou_core import assembly
    measure=Mock(return_value=workspace());plan=WindowLayoutPlan([1,2],mode,measure=measure)
    j=replace(job(),sequence=2,profile_id='id-2');scope=FillTestScope(2,'id-2',j.snapshot_id)
    build=Mock();transport=Mock(return_value=(Mock(),Mock()))
    monkeypatch.setattr(assembly,'assemble',build);monkeypatch.setattr(runtime,'_local_transport',transport)
    with pytest.raises(ValueError):runtime.create_runtime(folder=tmp_path,warning=Mock(),job=j,
        fill_only=False,fill_test_scope=scope,window_layouts=plan)
    measure.assert_not_called();transport.assert_not_called()
    _,close=runtime.create_runtime(folder=tmp_path,warning=Mock(),job=j,fill_only=True,
        fill_test_scope=scope,window_layouts=plan,capture_failures=False)
    close()
    kwargs=build.call_args.kwargs
    assert kwargs['arrange_window']==(mode=='tile')
    if mode=='tile':
        assert kwargs['location']==plan.get(2).location and kwargs['size']==plan.get(2).size
        measure.assert_called_once()
    else:measure.assert_not_called()


def test_scheduler_keeps_original_grid_when_resuming_with_fewer_pending_windows(scene):
    from xhs_assistant.publication_plans import PublicationPlans
    from xhs_assistant.publication_scheduler import PublicationScheduler
    keys=ready(scene,2);lib=scene[1];track=scene[4];plans=PublicationPlans(lib)
    pid=plans.save(plans.preview(track,keys,{1:1,2:1},0,0),simulation=False)
    scheduler=PublicationScheduler(lib,track,pid,{2:account(2)})
    assert scheduler.batch.window_layouts.sequences==(1,2)


def test_owned_drission_restores_and_applies_slot_then_keep_preserves_bounds(offline_test_boundary,tmp_path):
    with offline_test_boundary.owned_drission(tmp_path) as page:
        page.get('data:text/html,<input id="local" value="offline">')
        source=layout_from_measurements(raw_width=2560,raw_height=1440,screen_height=1440,
                                       work_area=(0,0,2560,1440))
        slot=grid_layouts(source,[1,2])[2]
        lifecycle=WindowLifecycle(lookup=lambda _: 'id-2',connect=lambda profile,args:page,
            geometry=slot.geometry,size=slot.size,location=slot.location,warning=lambda _:None)
        page.set.window.max()
        lifecycle.acquire(replace(job(),sequence=2,profile_id='id-2'))
        bounds=page.run_cdp('Browser.getWindowForTarget')['bounds']
        assert bounds['windowState']=='normal'
        assert abs(bounds['left']-slot.location[0])<=16 and abs(bounds['width']-slot.size[0])<=24
        page.set.window.mini()
        lifecycle.acquire(replace(job(),sequence=2,profile_id='id-2'))
        restored=page.run_cdp('Browser.getWindowForTarget')['bounds']
        assert restored['windowState']=='normal'
        keep=WindowLifecycle(lookup=lambda _: 'id-2',connect=lambda profile,args:page,
            geometry=None,size=None,location=None,warning=lambda _:None,arrange_window=False)
        keep.acquire(replace(job(),sequence=2,profile_id='id-2'))
        assert page.run_cdp('Browser.getWindowForTarget')['bounds']==restored
        assert page('#local').value=='offline'


def test_actual_driver_tiled_pipeline_fills_local_images_text_topics_and_product(browser_flow):
    core,page,j=browser_flow
    source=layout_from_measurements(raw_width=2560,raw_height=1440,screen_height=1440,
                                   work_area=(0,0,2560,1440))
    slot=grid_layouts(source,[1,2,3,4])[4]
    core.lifecycle.geometry=slot.geometry;core.lifecycle.size=slot.size;core.lifecycle.location=slot.location
    result=core.run(j,Event(),lambda _:None,'tiled-local-fill',fill_only=True)
    assert result['status']=='success' and result['filled'] and not result['attempted'],result
    bounds=page.run_cdp('Browser.getWindowForTarget')['bounds']
    assert bounds['windowState']=='normal' and abs(bounds['left']-slot.location[0])<=16
    assert page.run_js('return Number(window.name)')==0
