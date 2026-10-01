"""Read-only source selection; copy only image assets and note text, no credentials."""
import json, sqlite3, shutil, hashlib
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
DEST = Path(__file__).parent / 'data'
def seed():
    if (DEST/'catalog.json').exists(): return
    source = ROOT/'用户资料'
    c = sqlite3.connect((source/'xhs.sqlite3').as_uri()+'?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    evidence = []
    def copy(asset):
        row = c.execute('select * from assets where id=?',(asset,)).fetchone()
        p = source/row['path']
        dest = DEST/'assets'/p.name
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(p,dest)
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        assert h == hashlib.sha256(dest.read_bytes()).hexdigest()
        evidence.append({'source':str(p),'sha256':h})
        return str(dest.relative_to(DEST))
    product = c.execute("select * from products where images!='[]' limit 1").fetchone()
    if not product: raise RuntimeError('没有带图片的商品')
    refs = [copy(x) for x in json.loads(product['images'])]
    notes=[]
    for row in c.execute('select v.* from note_versions v join notes n on n.id=v.note_id where n.track_id=? and v.rowid=(select max(v2.rowid) from note_versions v2 where v2.note_id=v.note_id)',(product['track_id'],)).fetchall():
        ids=json.loads(row['images'])
        if 1 <= len(ids) <= 4:
            try: images=[copy(x) for x in ids]
            except (OSError,TypeError): continue
            notes.append({'id':row['note_id'],'version':row['id'],'title':row['title'],'body':row['body'],'images':images})
        if len(notes)==3: break
    c.close()
    if not notes: raise RuntimeError('没有适合的小篇样本')
    (DEST/'catalog.json').write_text(json.dumps({'product':{'id':product['id'],'name':product['name'],'images':refs},'notes':notes},ensure_ascii=False,indent=2),encoding='utf-8')
    (DEST/'source-check.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Copied',len(notes),'notes;',len(evidence),'verified images')
if __name__=='__main__': seed()
