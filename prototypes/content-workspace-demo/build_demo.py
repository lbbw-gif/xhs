"""Build a private, standalone preview from already-copied demo material."""
import base64
import json
import mimetypes
from pathlib import Path


def build():
    folder=Path(__file__).resolve().parent
    source=folder.parent/'skill-demo/data'
    catalog=json.loads((source/'catalog.json').read_text(encoding='utf-8'))
    def image(relative):
        path=(source/relative).resolve()
        if not path.is_relative_to(source.resolve()):raise ValueError('素材路径越界')
        return 'data:'+mimetypes.guess_type(str(path))[0]+';base64,'+base64.b64encode(path.read_bytes()).decode()
    assets={'product':[image(p) for p in catalog['product']['images']],
            'notes':[[image(p) for p in n['images']] for n in catalog['notes']]}
    output=folder/'index.html'
    output.write_text((folder/'demo.template.html').read_text(encoding='utf-8').replace('__DEMO_ASSETS__',json.dumps(assets)),encoding='utf-8')
    return output


if __name__=='__main__':
    print(build())
