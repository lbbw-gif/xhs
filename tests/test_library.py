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

def book(path,rows,dimension='A1:A1'):
    from xml.sax.saxutils import escape
    headers=['笔记ID','笔记标题','笔记内容','笔记话题','笔记图片','笔记链接']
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
    report=lib.import_items(track,items);assert report['added']==2 and not report['failed']
    assert lib.list_notes(other)==[]
    again=lib.preview(track,'note',workbook,folder)
    assert all(not i.selected for i in again)
    assert lib.import_items(track,again)['added']==0
    key=next(n['id'] for n in lib.list_notes(track) if n['external_id']=='n1')
    book(workbook,[['n1','变更标题','更新正文','话题','a.png','']])
    changed=lib.preview(track,'note',workbook,folder)
    assert changed[0].status=='新增来源版本'
    assert lib.import_items(track,changed)['versions']==1
    versions=lib.note_versions(key)
    assert len(versions)==2 and versions[1]['body']=='正文'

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
