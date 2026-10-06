import pytest
from PIL import Image
from test_skill_jobs import env, result
from xhs_assistant.library import sha
from xhs_assistant.storage import write_json


@pytest.mark.parametrize('actual,declared',[('PNG','Png'),('PNG','png'),('JPEG','Jpeg'),('WEBP','WebP'),('BMP','bmp')])
def test_receive_case_insensitive_preserves_payload_and_adopts(env,actual,declared):
    service,track,drafts,_=env
    batch=service.prepare(track,drafts[0],{});value=result(service,batch)
    for item in value['items']:
        a=item['attempts'][0];path=service.directory(batch)/a['output']
        Image.new('RGB',(50,70),'blue').save(path,format=actual)
        a['format']=declared;a['sha256']=sha(path)
    path=service.directory(batch)/'result.json';write_json(path,value);before=path.read_bytes()
    assert service.receive(batch['id'])
    assert all(a['value']['format']==declared for a in service.attempts(batch['id']))
    assert not service.receive(batch['id'])
    assert service.receive(batch['id'],force=True)
    service.adopt(batch['id'],[(a['slot_id'],a['attempt']) for a in service.attempts(batch['id'])])
    assert len(service.attempts(batch['id']))==2 and path.read_bytes()==before


@pytest.mark.parametrize('field,bad',[('format','JPEG'),('format',None),('format',42),('width',999),('height',999),('sha256','0'*64)])
def test_case_compatibility_does_not_relax_image_validation(env,field,bad):
    service,track,drafts,_=env
    batch=service.prepare(track,drafts[0],{});value=result(service,batch)
    value['items'][0]['attempts'][0][field]=bad
    write_json(service.directory(batch)/'result.json',value)
    with pytest.raises(ValueError):service.receive(batch['id'])
    assert not service.attempts(batch['id'])
