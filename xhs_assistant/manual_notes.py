"""Explicit separate application edition; ordinary entrypoint stays unchanged."""
from pathlib import Path
from uuid import uuid4

ENABLED = False
MARKER = 'manual-notes-edition.json'


def guard_directory(root):
    from .storage import write_json
    root = Path(root)
    marker = root / MARKER
    if ENABLED:
        if (root / 'xhs.sqlite3').exists() and not marker.exists():
            raise ValueError('手动笔记版使用独立资料，请选择新目录；不会打开原商品版数据库。')
    elif marker.exists():
        raise ValueError('这是手动笔记版资料，请使用对应应用打开。')


def ensure_collection(library, track):
    """Internal relation only, never a platform product ID."""
    if not ENABLED: raise ValueError('仅手动笔记版可创建无商品笔记。')
    from .library import now
    key = 'manual-notes:' + track
    def save(c):
        c.execute('INSERT OR IGNORE INTO products VALUES (?,?,?,?,?,?,?,?)',
                  (key,track,key,'手动笔记（不挂商品）','','','[]',now()))
    library.db.submit(save).result()
    return key


def create_note(library, track, title, body, topics, paths):
    if not ENABLED: raise ValueError('仅手动笔记版可创建无商品笔记。')
    if not title.strip() or not body.strip(): raise ValueError('请填写标题和正文。')
    if not paths: raise ValueError('请添加至少一张参考图。')
    from .title_policy import count_title
    if count_title(title)>20: raise ValueError('标题不能超过 20 字。')
    from .production import Production
    from .library import now,encode
    from .copywriting import seed_copy,Copywriting
    from .importers import ImageInput
    service=Production(library)
    with library.lock:
        product=ensure_collection(library,track)
        assets=[library.stage_asset(ImageInput(str(p))) for p in paths]
        plan,item,key=uuid4().hex,uuid4().hex,uuid4().hex
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            library.register(c,assets)
            c.execute('INSERT INTO production_plans VALUES (?,?,?,?)',(plan,track,'boost',now()))
            c.execute('INSERT INTO plan_items VALUES (?,?,?,?,?,?,?)',(item,plan,product,None,1,'{}','{}'))
            c.execute('INSERT INTO drafts VALUES (?,?,?,?,?,?,?,?)',(key,item,product,track,None,1,now(),now()))
            for position,a in enumerate(assets):
                c.execute('INSERT INTO image_slots VALUES (?,?,?,?,?,?)',(uuid4().hex,key,a['id'],position,1,None))
            service._snapshot(c,key,'手动创建无商品笔记')
            seed_copy(c,key)
            from .library import rows
            row=rows(c,'SELECT * FROM copy_drafts WHERE draft_id=?',(key,))[0]
            Copywriting.update(c,key,row,dict(title=title,body=body,topics=topics),'手动编辑')
        library.db.submit(save).result()
        return key


def is_manual_snapshot(snapshot):
    return snapshot.get('publication_mode') == 'manual_no_product'
