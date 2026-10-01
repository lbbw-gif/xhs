import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import tempfile, shutil
from pathlib import Path
from demo import Store,Window,DATA,read,write,QApplication

app=QApplication([])
with tempfile.TemporaryDirectory() as tmp:
    data=Path(tmp)/'data'; shutil.copytree(DATA,data)
    store=Store(data); root=store.export(0,'只替换耳饰')
    assert store.export(0,'ignored')==root
    try: store.export(1,'blocked')
    except ValueError: pass
    else: raise AssertionError('parallel batch accepted')
    store.simulate(0); rows,_=store.candidates(0); assert rows
    keys=[r['key'] for r in rows if r['status']=='ready']
    assert store.adopt(0,keys)==len(keys)
    assert store.adopt(0,keys)==0
    assert Store(data).state==store.state
    result=read(root/'result.json'); original=result['items'][0]['attempts'][0]['output']
    result['items'][0]['attempts'][0]['output']='../outside.png'; write(root/'result.json',result)
    try: store.candidates(0)
    except ValueError: pass
    else: raise AssertionError('path traversal accepted')
    result['items'][0]['attempts'][0]['output']=original; write(root/'result.json',result)
    win=Window(store); win.resize(1340,950); win.show(); app.processEvents()
    win.grab().save(str(Path(__file__).parent/'preview.png'))
    win.close()
print('PASS: export, single-active batch, simulated return, adoption, deduplication, restart, traversal rejection, GUI render')
