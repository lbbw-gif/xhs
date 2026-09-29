from io import BytesIO
import time
import pytest
from PIL import Image
from test_xhs_page import chromium, page
from xhs_assistant.integrations.image_upload import identical_pixels, ImageUpload


def jpeg(color='red'):
    out=BytesIO();Image.new('RGB',(24,32),color).save(out,format='JPEG');return out.getvalue()


def with_comment(content):
    comment=b'test metadata'
    return content[:2]+b'\xff\xfe'+(len(comment)+2).to_bytes(2,'big')+comment+content[2:]


def test_exact_pixels_allow_metadata_only_but_reject_changed_content():
    source=jpeg()
    assert identical_pixels(with_comment(source),source)
    assert not identical_pixels(source,jpeg('blue'))
    assert not identical_pixels(source,b'broken')
    with Image.open(BytesIO(source)) as image:
        exif=Image.Exif();exif[274]=6
        rotated=BytesIO();image.save(rotated,format='PNG',exif=exif)
        assert not identical_pixels(source,rotated.getvalue())
        profiled=BytesIO();image.save(profiled,format='PNG',icc_profile=b'different profile')
        assert not identical_pixels(source,profiled.getvalue())


@pytest.mark.parametrize('wrong_order',[False,True])
def test_dom_metadata_readback_preserves_order_requirement(page,wrong_order):
    source=[with_comment(jpeg('red')),with_comment(jpeg('blue'))]
    files=[dict(name=f'{i}.jpg',mimeType='image/jpeg',buffer=b) for i,b in enumerate(source)]
    page.locator('input[type=file]').set_input_files(files)
    page.evaluate('''async wrongOrder=>{
      const files=Array.from(document.querySelector('input[type=file]').files);
      const previews=Array.from(document.querySelectorAll('.img-container img'));
      for(let i=0;i<files.length;i++) {
        const bytes=new Uint8Array(await files[wrongOrder?files.length-1-i:i].arrayBuffer());
        const end=4+(bytes[4]*256+bytes[5]);
        const clean=new Uint8Array(2+bytes.length-end);clean.set(bytes.slice(0,2));clean.set(bytes.slice(end),2);
        previews[i].src=URL.createObjectURL(new Blob([clean],{type:'image/jpeg'}));
      }
    }''',wrong_order)
    reader=ImageUpload(page,lambda _:None)
    assert reader.matches(files,time.monotonic()+5,lambda:None) is (not wrong_order)
