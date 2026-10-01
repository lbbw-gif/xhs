import json, hashlib, shutil, sys
from pathlib import Path
from uuid import uuid4
from datetime import datetime
from PIL import Image, ImageDraw
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QListWidget,QPlainTextEdit,QScrollArea,QCheckBox,QMessageBox)
from PySide6.QtGui import QPixmap,QDesktopServices,QFontDatabase
from PySide6.QtCore import Qt,QTimer,QUrl

BASE=Path(__file__).resolve().parent
DATA=BASE/'data'
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def write(p,v):
    p.parent.mkdir(parents=True,exist_ok=True)
    t=p.with_suffix('.tmp'); t.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8'); t.replace(p)
def now(): return datetime.now().astimezone().isoformat()
def safe(root,relative):
    p=(root/relative).resolve()
    if Path(relative).is_absolute() or '..' in Path(relative).parts or not p.is_relative_to(root.resolve()): raise ValueError('结果路径越界')
    return p

class Store:
    def __init__(self,data=DATA):
        self.data=data; self.catalog=read(data/'catalog.json'); self.path=data/'session.json'
        self.state=read(self.path) if self.path.exists() else {'batches':{},'active':None}
    def save(self): write(self.path,self.state)
    def batch(self,i):
        key=self.state['batches'].get(str(i)); return self.data/'batches'/key if key else None
    def export(self,i,instructions):
        active=self.state['active']
        if active is not None and active!=i: raise ValueError('请先确认当前篇，或点击“结束本篇／跳过”再开始下一篇。')
        if self.batch(i):
            self.state['active']=i; self.save(); return self.batch(i)
        n=self.catalog['notes'][i]; p=self.catalog['product']; key=uuid4().hex
        root=self.data/'batches'/key; (root/'input').mkdir(parents=True)
        def cp(relative,name):
            src=self.data/relative; out=root/'input'/(name+src.suffix); shutil.copy2(src,out)
            return {'path':out.relative_to(root).as_posix(),'sha256':digest(out)}
        request={'protocol_version':1,'batch_id':key,'draft_id':n['id'],'product_id':p['id'],'draft_revision':0,'instructions':instructions,
            'references':[dict(role='product',**cp(x,f'product-{k}')) for k,x in enumerate(p['images'])],
            'targets':[dict(slot_id=f'slot-{k+1}',position=k+1,source_version=n['version'],**cp(x,f'target-{k+1}')) for k,x in enumerate(n['images'])]}
        write(root/'request.json',request)
        write(root/'receipt.json',{'request_sha256':digest(root/'request.json'),'adopted':[]})
        self.state['batches'][str(i)]=key; self.state['active']=i; self.save(); return root
    def candidates(self,i):
        root=self.batch(i)
        if not root or not (root/'result.json').exists(): return [],'等待 Skill 回传；也可以点击模拟按钮试流程。'
        req=read(root/'request.json'); result=read(root/'result.json'); receipt=read(root/'receipt.json')
        if digest(root/'request.json')!=receipt['request_sha256']: raise ValueError('任务清单被修改，请保留结果并重新建立批次。')
        if result['protocol_version']!=1 or result['batch_id']!=req['batch_id'] or result['draft_id']!=req['draft_id'] or result['request_sha256']!=receipt['request_sha256']: raise ValueError('回传任务身份不匹配')
        slots={x['slot_id'] for x in req['targets']}; seen=set(); rows=[]
        for item in result['items']:
            slot=item['slot_id']
            if slot not in slots or slot in seen: raise ValueError('未知或重复图片位置')
            seen.add(slot)
            if not item['attempts']: continue
            a=item['attempts'][-1]
            if not a.get('output'): continue
            p=safe(root,a['output'])
            if not p.is_relative_to((root/'output').resolve()) or digest(p)!=a['sha256']: raise ValueError('图片路径或哈希校验失败')
            with Image.open(p) as im:
                if im.size!=(a['width'],a['height']) or im.format!=a['format']: raise ValueError('图片属性不匹配')
                im.verify()
            rows.append({'slot':slot,'path':p,'attempt':a['attempt'],'status':item['status'],'issues':a['issues'],'key':f"{slot}:{a['attempt']}"})
        return rows,result.get('message','')
    def simulate(self,i):
        root=self.batch(i)
        if not root: raise ValueError('请先准备任务包')
        if (root/'result.json').exists(): raise ValueError('已有结果，不覆盖；可继续查看或采用。')
        req=read(root/'request.json'); items=[]; (root/'output').mkdir(exist_ok=True)
        for t in req['targets']:
            out=root/'output'/f"{t['slot_id']}-demo.png"
            with Image.open(root/t['path']) as original:
                im=original.convert('RGB'); d=ImageDraw.Draw(im); d.rectangle((0,0,im.width,65),fill='#234e70'); d.text((16,20),'DEMO ONLY - NOT AI EDITED',fill='white'); im.save(out)
            bad=t['position']==2
            items.append({'slot_id':t['slot_id'],'status':'needs_review' if bad else 'ready','attempts':[{'attempt':1,'status':'needs_review' if bad else 'ready','output':out.relative_to(root).as_posix(),'sha256':digest(out),'width':im.width,'height':im.height,'format':'PNG','issues':['模拟：产品比例需复核'] if bad else [],'tool':'offline-demo','model':None,'created_at':now()}]})
        write(root/'result.json',{'protocol_version':1,'batch_id':req['batch_id'],'draft_id':req['draft_id'],'request_sha256':digest(root/'request.json'),'state':'awaiting_review','message':'模拟回传：图片仅添加 DEMO 标记，未调用 AI、未替换耳饰。','updated_at':now(),'items':items})
    def adopt(self,i,keys):
        rows,_=self.candidates(i); root=self.batch(i); receipt=read(root/'receipt.json')
        chosen=[r for r in rows if r['key'] in keys and r['key'] not in receipt['adopted']]
        for r in chosen:
            folder=root/'adopted'; folder.mkdir(exist_ok=True); out=folder/f"{r['slot']}-{r['attempt']}{r['path'].suffix}"
            shutil.copy2(r['path'],out); receipt['adopted'].append(r['key'])
        receipt['next_step']='待去暗水印（Demo 不执行）'; write(root/'receipt.json',receipt)
        return len(chosen)

class Window(QWidget):
    def __init__(self,store=None):
        super().__init__(); self.store=store or Store(); self.i=0; self.fingerprint=None; self.checks=[]
        for font in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/msyhbd.ttc'):
            if Path(font).exists(): QFontDatabase.addApplicationFont(font)
        self.setWindowTitle('Skill 修图协作 · 独立 Demo'); self.resize(1280,850)
        self.setStyleSheet('QWidget{font-family:Microsoft YaHei;font-size:14px;color:#22334a;background:#f3f6fa} QPushButton{background:white;border:1px solid #cad5e3;border-radius:6px;padding:9px} QPushButton:hover{background:#e5eeff} QListWidget,QPlainTextEdit{background:white;border:1px solid #d9e0ea;border-radius:8px;padding:10px} QCheckBox{padding:6px}')
        outer=QVBoxLayout(self); title=QLabel('Skill 修图工作台'); title.setStyleSheet('font-size:26px;font-weight:bold'); outer.addWidget(title)
        outer.addWidget(QLabel('独立 Demo · 正式素材的只读副本 · 每篇一批 / 逐张生成 / 用户决定重做'))
        body=QHBoxLayout(); outer.addLayout(body); self.list=QListWidget(); self.list.setMaximumWidth(300); self.list.setWordWrap(True)
        for n in self.store.catalog['notes']: self.list.addItem(f"{n['title']}\n{len(n['images'])} 张图片")
        body.addWidget(self.list); right=QVBoxLayout(); body.addLayout(right,1)
        product=self.store.catalog['product']; right.addWidget(QLabel('替换商品参考：'+product['name']))
        refs=QHBoxLayout()
        for p in product['images'][:3]: refs.addWidget(self.picture(self.store.data/p,140))
        refs.addStretch(); right.addLayout(refs)
        self.instructions=QPlainTextEdit('将对标图中的耳饰替换为商品参考，保留人物、背景、构图和光线。尺寸或佩戴位置不明确时先询问，不自动重试。'); self.instructions.setMaximumHeight(72); right.addWidget(self.instructions)
        actions=QHBoxLayout(); right.addLayout(actions)
        for label,callback in [('① 准备任务包',self.prepare),('② 复制 Skill 指令',self.copy),('打开任务目录',self.folder),('模拟回传（不调用 AI）',self.simulate)]:
            b=QPushButton(label); b.clicked.connect(lambda checked=False,fn=callback:self.guard(fn)); actions.addWidget(b)
        self.status=QLabel(); self.status.setWordWrap(True); right.addWidget(self.status)
        self.scroll=QScrollArea(); self.scroll.setWidgetResizable(True); right.addWidget(self.scroll,1)
        footer=QHBoxLayout(); right.addLayout(footer)
        for label,callback in [('③ 采用勾选结果',self.adopt),('复制勾选图片重做指令',self.retry),('结束本篇／跳过',self.finish)]:
            b=QPushButton(label); b.clicked.connect(lambda checked=False,fn=callback:self.guard(fn)); footer.addWidget(b)
        right.addWidget(QLabel('采用仅保存到 Demo 目录；去暗水印显示为下一步，不调用处理引擎。'))
        self.list.currentRowChanged.connect(self.select); self.list.setCurrentRow(0)
        self.timer=QTimer(self); self.timer.timeout.connect(self.poll); self.timer.start(1800)
    def picture(self,p,size=290):
        label=QLabel(); label.setAlignment(Qt.AlignCenter); label.setPixmap(QPixmap(str(p)).scaled(size,size,Qt.KeepAspectRatio,Qt.SmoothTransformation)); return label
    def guard(self,fn):
        try: fn()
        except Exception as e: QMessageBox.warning(self,'未完成',str(e))
    def select(self,i): self.i=i; self.fingerprint=None; self.refresh()
    def refresh(self):
        self.checks=[]; w=QWidget(); layout=QVBoxLayout(w); root=self.store.batch(self.i)
        try: rows,message=self.store.candidates(self.i)
        except Exception as e: rows=[]; message='结果未接收：'+str(e)
        mapped={r['slot']:r for r in rows}; adopted=read(root/'receipt.json')['adopted'] if root else []
        note=self.store.catalog['notes'][self.i]
        for k,p in enumerate(note['images']):
            slot=f'slot-{k+1}'; row=mapped.get(slot); line=QHBoxLayout(); layout.addLayout(line)
            left=QVBoxLayout(); left.addWidget(QLabel(f'原图 {k+1}')); left.addWidget(self.picture(self.store.data/p)); line.addLayout(left)
            col=QVBoxLayout(); line.addLayout(col)
            if row:
                cb=QCheckBox(('已采用' if row['key'] in adopted else ('需复核' if row['status']=='needs_review' else '待确认'))+f' · 图片 {k+1}')
                cb.setChecked(row['status']=='ready' and row['key'] not in adopted); self.checks.append((cb,row)); col.addWidget(cb); col.addWidget(self.picture(row['path'])); col.addWidget(QLabel('；'.join(row['issues'])))
            else: col.addWidget(QLabel('等待本张结果'))
        self.scroll.setWidget(w); self.status.setText(('已准备任务包 · ' if root else '待准备 · ')+message+f'  已采用 {len(adopted)}/{len(note["images"])}')
    def poll(self):
        root=self.store.batch(self.i); f=root/'result.json' if root else None
        sig=(f.stat().st_mtime_ns,f.stat().st_size) if f and f.exists() else None
        if sig!=self.fingerprint: self.fingerprint=sig; self.refresh()
    def prepare(self): self.store.export(self.i,self.instructions.toPlainText()); self.refresh()
    def copy(self):
        root=self.store.batch(self.i)
        if not root: raise ValueError('请先准备任务包，并确认商品参考适合当前笔记。')
        QApplication.clipboard().setText(f'请使用 $xhs-app-image-assistant 处理任务包：{root / "request.json"}。仅本篇，逐张修图，不自动重试。'); self.status.setText('指令已复制：粘贴到 Codex 新任务即可；Demo 会自动检查结果。')
    def folder(self):
        root=self.store.batch(self.i)
        if not root: raise ValueError('请先准备任务包')
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(root)))
    def simulate(self): self.store.simulate(self.i); self.refresh()
    def adopt(self):
        count=self.store.adopt(self.i,[r['key'] for cb,r in self.checks if cb.isChecked()]); self.refresh(); self.status.setText(f'本次采用 {count} 张（仅 Demo）；下一步：去暗水印，尚未执行。')
    def retry(self):
        slots=[r['slot'] for cb,r in self.checks if cb.isChecked()]
        if not slots: raise ValueError('请勾选要重做的图片')
        root=self.store.batch(self.i); QApplication.clipboard().setText(f'使用 $xhs-app-image-assistant 对 {root / "request.json"} 中这些图片重做一次：{", ".join(slots)}。请先询问我具体修改意见，保留旧结果。'); self.status.setText('重做指令已复制，不会自动调用 AI。')
    def finish(self):
        if self.store.state['active']==self.i: self.store.state['active']=None; self.store.save()
        self.list.setCurrentRow(min(self.i+1,self.list.count()-1))

if __name__=='__main__':
    app=QApplication(sys.argv); win=Window(); win.showMaximized(); sys.exit(app.exec())
