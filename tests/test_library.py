import json
import sqlite3
from pathlib import Path
from zipfile import ZipFile
import pytest
from PIL import Image
from xhs_assistant.storage import Runtime,APP_ID,SCHEMA_VERSION
from xhs_assistant.library import Library
from xhs_assistant.importers import ImageInput, Candidate, preview_notes, preview_products, zip_entries

@pytest.fixture
def lib(tmp_path):
    r=Runtime(tmp_path/'data');s=Library(r)
    yield s
    r.close()

def picture(path,color='red'):
    path.parent.mkdir(parents=True,exist_ok=True);Image.new('RGB',(20,30),color).save(path);return path


def test_delete_product_preserves_shared_assets_and_track_boundary(lib,tmp_path):
    track=lib.save_track('耳饰');other=lib.save_track('项链')
    photo=picture(tmp_path/'original.png');original=photo.read_bytes()
    product=lib.save_product(track,'delete-me',images=[ImageInput(str(photo))])
    survivor=lib.save_product(track,'keep-me',images=[ImageInput(str(photo))])
    assets=lib.query('SELECT * FROM assets')
    paths=lib.paths(lib.list_products(track)[0]['images'])
    with pytest.raises(ValueError,match='当前赛道'):lib.delete_product(other,product)
    lib.delete_product(track,product)
    assert [p['id'] for p in lib.list_products(track)]==[survivor]
    assert lib.query('SELECT * FROM assets')==assets
    assert photo.read_bytes()==original and all(p.read_bytes()==original for p in paths)
    with pytest.raises(ValueError,match='不存在'):lib.delete_product(track,product)
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_delete_product_removes_exclusive_photos_and_preserves_note_assets(lib,tmp_path):
    from xhs_assistant.skill_jobs import SkillJobs
    track=lib.save_track('耳饰')
    real=picture(tmp_path/'real.png','red')
    wearing=picture(tmp_path/'wearing.png','blue')
    shared=picture(tmp_path/'shared.png','green')
    product=lib.save_product(track,'delete-me',images=[ImageInput(str(real)),ImageInput(str(shared))])
    SkillJobs(lib).save_references(track,product,{'product_paths':[str(real),str(shared)],'wearing_paths':[str(wearing)]})
    lib.import_items(track,[Candidate('note','n','标题','正文',images=[ImageInput(str(shared))],
                                     source_key='n',fingerprint='v1')])
    lib.import_items(track,[Candidate('note','n','新版','正文',source_key='n',fingerprint='v2')])
    assets={Path(a['source']).stem:lib.root/a['path'] for a in lib.query('SELECT * FROM assets')}

    assert lib.delete_product(track,product)==(2,1,[])
    assert not assets['real'].exists() and not assets['wearing'].exists()
    assert assets['shared'].read_bytes()==shared.read_bytes()
    assert real.is_file() and wearing.is_file()
    assert len(lib.note_versions(lib.list_notes(track)[0]['id']))==2
    assert lib.query('SELECT * FROM skill_preferences')==[]


@pytest.mark.parametrize('reference',['plan','draft'])
def test_delete_product_refuses_related_records(lib,reference):
    from xhs_assistant.production import Production
    track=lib.save_track('耳饰');product=lib.save_product(track,'protected')
    service=Production(lib)
    if reference=='plan':
        def seed(c):
            c.execute("INSERT INTO production_plans VALUES ('plan',?,'spread','now')",(track,))
            c.execute("INSERT INTO plan_items VALUES ('item','plan',?,5,1,'{}','{}')",(product,))
        lib.db.submit(seed).result()
    else:
        lib.import_items(track,[Candidate('note','n','标题','正文',source_key='n',fingerprint='n')])
        service.create_plan(service.preview(track,product,'spread',5,1))
    tables=('products','publication_baselines','plan_items','drafts')
    before={t:lib.query('SELECT * FROM '+t) for t in tables}
    if reference=='plan':
        lib.delete_product(track,product)
        assert all(lib.query('SELECT * FROM '+t)==[] for t in tables)
        assert lib.query('SELECT * FROM production_plans')==[]
        return
    with pytest.raises(ValueError,match='暂不能删除'):lib.delete_product(track,product)
    assert before=={t:lib.query('SELECT * FROM '+t) for t in tables}

def book(path,rows,dimension='A1:A1'):
    from xml.sax.saxutils import escape
    headers=['笔记ID','笔记标题','笔记内容','笔记话题','笔记图片','笔记链接','笔记图片链接']
    xml=[]
    for n,row in enumerate([headers]+rows,1):
        cells=''.join(f'<c r="{chr(65+i)}{n}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>' for i,v in enumerate(row))
        xml.append(f'<row r="{n}">{cells}</row>')
    with ZipFile(path,'w') as z:
        z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="笔记" r:id="s1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="s1" Target="worksheets/sheet3.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet3.xml',f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><dimension ref="{dimension}"/><sheetData>'+''.join(xml)+'</sheetData></worksheet>')
    return path

def test_products_track_unique_and_order_survive_restart(lib,tmp_path):
    a=lib.save_track('耳饰');b=lib.save_track('项链')
    image1=picture(tmp_path/'one.png');image2=picture(tmp_path/'two.png','blue')
    original=image1.read_bytes()
    key=lib.save_product(a,'000123',images=[ImageInput(str(image1)),ImageInput(str(image2))])
    assert lib.list_products(b)==[]
    with pytest.raises(ValueError):lib.save_product(b,'000123')
    p=lib.list_products(a)[0];ids=json.loads(p['images'])
    lib.save_product(a,'000123',name='耳钉',images=ids[::-1],product_id=key)
    root=lib.root;lib.runtime.close()
    runtime=Runtime(root)
    try:
        saved=Library(runtime).list_products(a)[0]
        assert saved['external_id']=='000123' and json.loads(saved['images'])==ids[::-1]
    finally:runtime.close()
    assert image1.read_bytes()==original

def test_notes_missing_dimension_duplicate_and_versions(lib,tmp_path):
    track=lib.save_track('耳饰');other=lib.save_track('项链')
    folder=tmp_path/'images';picture(folder/'a.png')
    workbook=book(tmp_path/'notes.xlsx',[['n1','标题','正文','话题','a.png',''],['n2','无图','','','missing.png','']])
    items=lib.preview(track,'note',workbook,folder)
    assert len(items)==2 and len(items[0].images)==1 and items[1].warnings
    assert not items[1].selected
    items[1].selected=True  # Explicit user choice may import an incomplete reference.
    report=lib.import_items(track,items);assert report['added']==2 and not report['failed']
    assert lib.list_notes(other)==[]
    again=lib.preview(track,'note',workbook,folder)
    assert all(not i.selected for i in again)
    assert lib.import_items(track,again)['added']==0
    key=next(n['id'] for n in lib.list_notes(track) if n['external_id']=='n1')
    book(workbook,[['n1','变更标题','更新正文','话题','a.png','']])
    changed=lib.preview(track,'note',workbook,folder)
    assert changed[0].status=='重复，跳过' and not changed[0].selected
    assert lib.import_items(track,changed)['versions']==0
    versions=lib.note_versions(key)
    assert len(versions)==1 and versions[0]['body']=='正文'

def test_ambiguous_names_are_not_guessed(tmp_path):
    folder=tmp_path/'images';picture(folder/'a'/'same.png');picture(folder/'b'/'same.png','blue')
    workbook=book(tmp_path/'notes.xlsx',[['n1','标题','正文','','same.png','']])
    item=preview_notes(workbook,folder)[0]
    assert item.images==[] and any('重名' in w for w in item.warnings)

def test_changed_source_after_preview_is_rejected(lib,tmp_path):
    track=lib.save_track('耳饰');folder=tmp_path/'images';p=picture(folder/'one.png')
    workbook=book(tmp_path/'notes.xlsx',[['n1','标题','正文','','one.png','']])
    items=lib.preview(track,'note',workbook,folder);picture(p,'blue')
    report=lib.import_items(track,items)
    assert len(report['failed'])==1 and lib.list_notes(track)==[]

def test_invalid_image_not_registered(lib,tmp_path):
    track=lib.save_track('耳饰');p=tmp_path/'bad.png';p.write_bytes(b'not an image')
    with pytest.raises(Exception):lib.save_product(track,'1',images=[ImageInput(str(p))])
    assert lib.list_products(track)==[] and lib.query('SELECT * FROM assets')==[]

def test_product_folder_ambiguous_suffix_requires_selection(tmp_path):
    picture(tmp_path/'0000123'/'1.png');picture(tmp_path/'0000123 (2)'/'1.png')
    rows=preview_products(tmp_path)
    assert rows[0].external_id=='0000123' and rows[0].selected
    assert not rows[1].selected and rows[1].warnings

@pytest.mark.parametrize('name',['../evil.png','C:/evil.png','/evil.png','a/../../evil.png'])
def test_unsafe_zip_rejected(tmp_path,name):
    path=tmp_path/'bad.zip'
    with ZipFile(path,'w') as z:z.writestr(name,b'x')
    with ZipFile(path) as z:
        with pytest.raises(ValueError):zip_entries(z)

def test_backup_restore_associations_and_tamper(lib,tmp_path):
    track=lib.save_track('耳饰');pic=picture(tmp_path/'image.png')
    lib.save_product(track,'0001',name='商品',images=[ImageInput(str(pic))])
    workbook=book(tmp_path/'notes.xlsx',[['n1','标题','正文','话题','image.png','']])
    lib.import_items(track,lib.preview(track,'note',workbook,tmp_path))
    archive=tmp_path/'backup.zip';lib.backup(archive)
    target=tmp_path/'restored';Library.restore(archive,target)
    r=Runtime(target)
    try:
        restored=Library(r)
        assert len(restored.list_products(track))==1 and len(restored.list_notes(track))==1
        assert restored.audit_assets()=={'damaged':[],'unregistered':[]}
        assert json.loads(restored.list_products(track)[0]['images'])==json.loads(lib.list_products(track)[0]['images'])
    finally:r.close()
    with pytest.raises(ValueError):Library.restore(archive,target)
    with ZipFile(archive) as z: content={n:z.read(n) for n in z.namelist()}
    asset=next(n for n in content if n.startswith('assets/'));content[asset]=b'damaged'
    bad=tmp_path/'tampered.zip'
    with ZipFile(bad,'w') as z:
        for n,data in content.items():z.writestr(n,data)
    with pytest.raises(ValueError):Library.restore(bad,tmp_path/'invalid')
    assert not (tmp_path/'invalid').exists()

def test_m0_upgrade_creates_backup_and_preserves_data(tmp_path):
    directory=tmp_path/'old';directory.mkdir();path=directory/'xhs.sqlite3'
    c=sqlite3.connect(path);c.execute('CREATE TABLE app_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
    c.execute("INSERT INTO app_meta VALUES ('marker','preserved')");c.execute(f'PRAGMA application_id={APP_ID}');c.execute('PRAGMA user_version=1');c.commit();c.close()
    r=Runtime(directory)
    try:assert r.db.get('marker')=='preserved' and r.db.health().result()['schema_version']==SCHEMA_VERSION
    finally:r.close()
    backups=list((directory/'backups').glob(f'before-v{SCHEMA_VERSION}-*.sqlite3'));assert len(backups)==1
    c=sqlite3.connect(backups[0]);assert c.execute('PRAGMA user_version').fetchone()[0]==1;c.close()


def test_track_overview_and_delete_guards(lib):
    from xhs_assistant.production import Production
    empty=lib.save_track('空赛道');used=lib.save_track('有资料')
    product=lib.save_product(used,'product')
    lib.import_items(used,[Candidate('note','n','标题','正文',source_key='n',fingerprint='n')])
    p=Production(lib);p.create_plan(p.preview(used,product,'spread',5,2))
    overview={r['id']:r for r in lib.track_overview()}
    assert tuple(overview[used][k] for k in ('products','notes','tasks'))==(1,1,2)
    with pytest.raises(ValueError,match='1 条商品.*1 条对标笔记.*2 条任务'):lib.delete_track(used)
    lib.db.submit(lambda c:c.execute('INSERT INTO copy_preferences VALUES (?,?)',(empty,'{}'))).result()
    lib.delete_track(empty)
    assert lib.query('SELECT * FROM copy_preferences')==[]
    assert [r['id'] for r in lib.track_overview()]==[used]
    with pytest.raises(ValueError,match='不存在'):lib.delete_track(empty)
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_full_cleanup_notes_versions_assets_and_track(lib,tmp_path):
    from xhs_assistant.production import Production
    track=lib.save_track('待清理');other=lib.save_track('保留')
    photo=picture(tmp_path/'source.png');original=photo.read_bytes()
    candidate=lambda version:Candidate('note','n','标题'+version,'正文',images=[ImageInput(str(photo))],source_key='n',fingerprint=version)
    lib.import_items(track,[candidate('v1')]);lib.import_items(other,[candidate('v1')])
    note=lib.list_notes(track)[0]['id'];product=lib.save_product(track,'p')
    p=Production(lib);keys=p.create_plan(p.preview(track,product,'spread',5,2))
    lib.import_items(track,[candidate('v2')])
    unused=Candidate('note','unused','未引用','正文',source_key='unused',fingerprint='1')
    lib.import_items(track,[unused]);unused_id=next(n['id'] for n in lib.list_notes(track) if n['external_id']=='unused')
    with pytest.raises(ValueError,match='整批未删除'):lib.delete_notes(track,[unused_id,note])
    assert len(lib.list_notes(track))==2 and len(lib.note_versions(note))==2
    with pytest.raises(ValueError):lib.delete_notes(other,[note])
    with pytest.raises(ValueError):lib.delete_notes(track,[unused_id,'missing'])
    p.delete_tasks(track,keys)
    lib.delete_notes(track,[note,unused_id]);lib.delete_product(track,product)
    lib.db.submit(lambda c:c.execute("INSERT INTO production_plans VALUES ('orphan',?,'spread','now')",(track,))).result()
    lib.delete_track(track)
    assert [t['id'] for t in lib.track_overview()]==[other]
    assert len(lib.list_notes(other))==1 and lib.note_versions(note)==[]
    assert photo.read_bytes()==original
    for asset in lib.query('SELECT id FROM assets'):
        assert lib.paths([asset['id']])[0].read_bytes()==original
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_delete_track_cleans_legacy_binding_and_empty_plan(lib):
    second = lib.save_track('历史赛道')
    assert all('browser_sequence' not in row for row in lib.track_overview())

    def seed_empty_plan(c):
        c.execute('INSERT INTO track_browser_bindings VALUES (?,?)', (second, 8))
        c.execute("INSERT INTO publication_plans VALUES ('legacy',?,'paused',1,1,0,0,0,0,'now','now')", (second,))
        c.execute("INSERT INTO publication_plan_windows(plan_id,sequence,position,quantity) VALUES ('legacy',8,0,0)")
        c.execute("INSERT INTO publication_execution_owner VALUES (1,'legacy')")
    lib.db.submit(seed_empty_plan).result()
    lib.delete_track(second)
    for table in ('track_browser_bindings', 'publication_plans', 'publication_plan_windows', 'publication_execution_owner'):
        assert lib.query(f'SELECT * FROM {table}') == []
    assert lib.query('PRAGMA foreign_key_check')==[]


def test_browser_binding_schema_upgrade_and_backup_restore(tmp_path):
    runtime=Runtime(tmp_path/'old');lib=Library(runtime)
    track=lib.save_track('保留赛道')
    lib.db.submit(lambda c:c.execute('DROP TABLE track_browser_bindings')).result()
    for table in ('skill_attempts','skill_batches','skill_preferences','topic_aliases','topic_sources','topics','topic_preferences','draft_sources'):
        lib.db.submit(lambda c,t=table:c.execute('DROP TABLE '+t)).result()
    lib.db.submit(lambda c:(c.execute('DROP TABLE note_field_sampling'),c.execute('PRAGMA user_version=9'))).result()
    runtime.close()
    runtime=Runtime(tmp_path/'old');lib=Library(runtime)
    try:
        assert lib.query('SELECT * FROM track_browser_bindings') == []
        lib.db.submit(lambda c: c.execute('INSERT INTO track_browser_bindings VALUES (?,?)', (track, 12))).result()
        backup=tmp_path/'binding.zip';lib.backup(backup)
        Library.restore(backup,tmp_path/'restored')
    finally:runtime.close()
    runtime=Runtime(tmp_path/'restored')
    try:assert Library(runtime).query('SELECT * FROM track_browser_bindings') == [{'track_id': track, 'sequence': 12}]
    finally:runtime.close()


def test_product_excel_export_preview_import_and_duplicates(lib,tmp_path):
    source=book(tmp_path/'products.xlsx',[['0000123','耳饰'],['6aa121a9c0b0790015a4377e','项链'],['0000123','重复'],['','缺ID']])
    with ZipFile(source) as z:entries={n:z.read(n) for n in z.namelist()}
    key='xl/worksheets/sheet3.xml'
    entries[key]=entries[key].replace('笔记ID'.encode(),'itemId'.encode()).replace('笔记标题'.encode(),'商品标题'.encode())
    with ZipFile(source,'w') as z:
        for n,data in entries.items():z.writestr(n,data)
    original=source.read_bytes();track=lib.save_track('Excel')
    items=lib.preview(track,'product',source)
    assert len(items)==4 and [i.selected for i in items]==[True,True,False,False]
    report=lib.import_items(track,items)
    assert report['added']==2 and report['failed']==[]
    products=lib.list_products(track)
    assert {p['external_id'] for p in products}=={'0000123','6aa121a9c0b0790015a4377e'}
    assert {p['name'] for p in products}=={'耳饰','项链'}
    assert all(p['images']=='[]' for p in products)
    assert not any(i.selected for i in lib.preview(track,'product',source))
    assert source.read_bytes()==original


def test_note_zip_id_numeric_order_and_mismatch(tmp_path):
    photo=picture(tmp_path/'sample.jpg').read_bytes()
    archive=tmp_path/'attachments.zip'
    with ZipFile(archive,'w') as z:
        for suffix in ['(10)','(2)','',*['('+str(i)+')' for i in range(1,10) if i!=2]]:
            z.writestr('nested/n1'+suffix+'.jpg',photo)
        z.writestr('n2.jpg',photo);z.writestr('n2(2).jpg',photo)
        z.writestr('n3.jpg',photo);z.writestr('n3(1).jpg',photo)
    workbook=book(tmp_path/'notes.xlsx',[
        ['n1','标题','正文','',','.join('old'+str(i)+'.jpg' for i in range(11)),''],
        ['n2','缺号','正文','','a.jpg,b.jpg',''],
        ['n3','数量不符','正文','','a.jpg','']])
    items=preview_notes(workbook,archive)
    assert [i.name for i in items[0].images]==['n1.jpg']+['n1('+str(i)+').jpg' for i in range(1,11)]
    assert not items[0].selected and items[0].warnings and '原图顺序待核对' in items[0].image_match
    assert all(not i.selected and not i.images and i.warnings for i in items[1:])


def test_note_zip_checks_source_image_order_before_import(lib, tmp_path, monkeypatch):
    import hashlib
    from xhs_assistant import importers

    first = picture(tmp_path / 'first.jpg', 'blue').read_bytes()
    second = picture(tmp_path / 'second.jpg', 'red').read_bytes()
    archive = tmp_path / 'attachments.zip'
    with ZipFile(archive, 'w') as z:
        for note_id in ('n1', 'n2', 'n3'):
            z.writestr(f'{note_id}.jpg', second)
            z.writestr(f'{note_id}(1).jpg', first)
    base = 'https://sns-img-hw.xhscdn.com/'
    first_url, second_url = base + 'first', base + 'second'
    workbook = book(tmp_path / 'notes.xlsx', [
        ['n1', '已核验', '正文', '', 'a.jpg,b.jpg', '', first_url + '\n' + second_url],
        ['n2', '图片不符', '正文', '', 'a.jpg,b.jpg', '', first_url + ',' + base + 'other'],
        ['n3', '外部链接', '正文', '', 'a.jpg,b.jpg', '', first_url + ',https://other.example/image'],
    ])
    digests = {
        first_url: hashlib.sha256(first).hexdigest(),
        second_url: hashlib.sha256(second).hexdigest(),
        base + 'other': 'different',
    }
    monkeypatch.setattr(importers, 'note_image_digest', digests.__getitem__)
    track = lib.save_track('图序')
    verified, *unverified = lib.preview(track, 'note', workbook, archive)
    assert verified.selected and not verified.warnings
    assert [i.name for i in verified.images] == ['n1(1).jpg', 'n1.jpg']
    assert all(not i.selected and importers.NOTE_IMAGE_ORDER_WARNING in i.warnings for i in unverified)
    assert lib.import_items(track, [verified, *unverified])['added'] == 1
    stored = lib.note_versions(lib.list_notes(track)[0]['id'])[0]
    assert [p.read_bytes() for p in lib.paths(stored['images'])] == [first, second]


def test_attachment_name_header_and_exact_match_priority(tmp_path):
    photo=picture(tmp_path/'sample.jpg').read_bytes();archive=tmp_path/'images.zip'
    with ZipFile(archive,'w') as z:
        z.writestr('exact.jpg',photo);z.writestr('n1.jpg',photo)
    workbook=book(tmp_path/'notes.xlsx',[['n1','标题','正文','','exact.jpg','']])
    with ZipFile(workbook) as z:entries={n:z.read(n) for n in z.namelist()}
    entries['xl/worksheets/sheet3.xml']=entries['xl/worksheets/sheet3.xml'].replace('笔记图片'.encode(),'附件名称'.encode())
    with ZipFile(workbook,'w') as z:
        for name,data in entries.items():z.writestr(name,data)
    item=preview_notes(workbook,archive)[0]
    assert [i.name for i in item.images]==['exact.jpg'] and item.selected


def test_attachment_names_preserve_commas_in_filename(tmp_path):
    folder=tmp_path/'images'
    picture(folder/'耳饰，日常,推荐-图1.jpg');picture(folder/'第二张.jpg')
    workbook=book(tmp_path/'notes.xlsx',[['n1','标题','正文','','耳饰，日常,推荐-图1.jpg,第二张.jpg','']])
    item=preview_notes(workbook,folder)[0]
    assert [i.name for i in item.images]==['耳饰，日常,推荐-图1.jpg','第二张.jpg']
    assert not item.warnings and item.selected
