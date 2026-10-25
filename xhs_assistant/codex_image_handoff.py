"""Program-owned, append-only image handoff. Model paths are diagnostic text only."""
import copy
import json
import os
import shutil
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4

from PIL import Image
from .library import sha
from .storage import write_json

CONTRACT='codex-image-handoff-v1'
EXTENSIONS={'.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff','.gif'}


def image_info(path):
    with Image.open(path) as im:
        info=dict(width=im.width,height=im.height,format=im.format)
        im.verify()
    if not info['width'] or not info['height']:raise ValueError('图片尺寸无效。')
    return info


def local(root,value):
    path=Path(value)
    if path.is_absolute() or '..' in path.parts:raise ValueError('交接路径必须位于当前任务包内。')
    resolved=(root/path).resolve()
    if not resolved.is_relative_to(root.resolve()):raise ValueError('交接路径越界。')
    return resolved


def check_manifest(root,batch,value):
    if (value.get('contract')!=CONTRACT or value.get('protocol_version')!=1 or
        any(value.get(f)!=batch[k] for f,k in [('batch_id','id'),('draft_id','draft_id'),('request_sha256','request_sha')])):
        raise ValueError('图片交接清单身份不符。')
    expected={t['slot_id'] for t in json.loads(batch['request'])['targets']}
    seen=set();rounds=set();outputs=set()
    for item in value['items']:
        slot=item['slot_id']
        if slot not in expected or slot in seen:raise ValueError('交接清单图片位置重复或不属于本批。')
        seen.add(slot);last=0
        for attempt in item['attempts']:
            if attempt['attempt']<=last or attempt['round_id'] in rounds or attempt['output'] in outputs:
                raise ValueError('交接尝试记录重复或顺序错误。')
            last=attempt['attempt'];rounds.add(attempt['round_id']);outputs.add(attempt['output'])
            path=local(root,attempt['output'])
            if not path.is_relative_to((root/'output').resolve()) or sha(path)!=attempt['sha256'] or image_info(path)!= {k:attempt[k] for k in ('width','height','format')}:
                raise ValueError('交接图片哈希、尺寸或格式变化。')
    if seen!=expected:raise ValueError('交接清单缺少本批图片位置。')


def publish(root,batch,receipt):
    if sha(root/'request.json')!=batch['request_sha']:raise ValueError('任务包请求哈希变化，停止发布。')
    manifest=root/'image-result.json'
    if manifest.exists():
        value=json.loads(manifest.read_text(encoding='utf-8'))
        check_manifest(root,batch,value)
    else:
        value=dict(contract=CONTRACT,protocol_version=1,batch_id=batch['id'],draft_id=batch['draft_id'],
                   request_sha256=batch['request_sha'],state='awaiting_review',items=[dict(slot_id=t['slot_id'],status='pending',attempts=[]) for t in json.loads(batch['request'])['targets']])
        # An interrupted first publication can be rebuilt from immutable local receipts.
        for old in sorted((root/'rounds').glob('*/image-receipt.json')):
            prior=json.loads(old.read_text(encoding='utf-8'))
            if prior.get('batch_id')!=batch['id'] or prior.get('batch_request_sha256')!=batch['request_sha']:
                raise ValueError('历史图片回执不属于当前任务。')
            item=next(i for i in value['items'] if i['slot_id']==prior['slot_id'])
            item['attempts'].append(prior['attempt']);item['status']=prior['attempt']['status']
    value=copy.deepcopy(value)
    item=next(i for i in value['items'] if i['slot_id']==receipt['slot_id'])
    attempt=receipt['attempt']
    existing=next((a for a in item['attempts'] if a['round_id']==receipt['round_id']),None)
    if existing and existing!=attempt:raise ValueError('已发布图片交接记录不能改写。')
    if not existing:item['attempts'].append(attempt)
    item['status']=attempt['status'];value['executor_id']=receipt['executor_id'];value['updated_at']=datetime.now(timezone.utc).isoformat()
    value['state']='running' if any(i['status']=='pending' for i in value['items']) else 'awaiting_review'
    check_manifest(root,batch,value)
    write_json(manifest,value)


def collect(jobs,record,result,generated_root,before,started_epoch,ended_epoch):
    batch=jobs.batch(record['batch_id']);root=jobs.directory(batch['id']);request=json.loads(record['request'])
    if sha(root/'request.json')!=batch['request_sha']:raise ValueError('任务包请求哈希变化，停止交接。')
    session=batch['session_id'];allowed=(generated_root/session).resolve()
    if not allowed.is_relative_to(generated_root.resolve()):raise ValueError('生成会话目录越界。')
    candidates=[]
    for path in allowed.rglob('*'):
        if not path.is_file() or str(path.resolve()) in before or path.suffix.lower() not in EXTENSIONS:continue
        resolved=path.resolve()
        if not resolved.is_relative_to(allowed):raise ValueError('本轮生成文件路径越界。')
        if started_epoch-2<=resolved.stat().st_mtime<=ended_epoch+2:candidates.append(resolved)
    if len(candidates)!=1:
        raise ValueError('本轮没有可接收的新图片；已停止后续生成，未自动重试。' if not candidates else '本轮发现多张新图片，无法唯一归属；已保留文件，未自动选择或重试。')
    source=candidates[0];info=image_info(source);digest=sha(source)
    if not (root/'output').resolve().is_relative_to(root.resolve()):raise ValueError('任务输出目录越界。')
    attempt_no=sum(1 for r in jobs.rounds(batch['id']) if r['kind']=='image' and r['slot_id']==record['slot_id'] and r['ordinal']<=record['ordinal'])
    extension={'PNG':'.png','JPEG':'.jpg','WEBP':'.webp','BMP':'.bmp','TIFF':'.tiff','GIF':'.gif'}.get(info['format'])
    if not extension:raise ValueError('不支持的真实图片格式。')
    output=root/'output'/f"{record['slot_id']}-a{attempt_no:04d}{extension}"
    if output.exists():
        if sha(output)!=digest or image_info(output)!=info:raise ValueError('已有同名结果不同，拒绝覆盖。')
    else:
        temp=output.with_name('.handoff-'+uuid4().hex[:12]+'.tmp')
        created=False
        try:
            with source.open('rb') as src,temp.open('xb') as dst:
                created=True
                shutil.copyfileobj(src,dst);dst.flush();os.fsync(dst.fileno())
            if sha(temp)!=digest or sha(source)!=digest or image_info(temp)!=info:raise ValueError('图片复制期间发生变化。')
            os.link(temp,output) # Atomic creation without overwriting an existing result.
        finally:
            if created:temp.unlink(missing_ok=True)
    corrected=dict(result)
    declared=result.get('image_path')
    corrected.update(image_status='generated',image_path=str(source),saved_image=str(output),image_sha256=digest)
    if not result.get('image_tool'):corrected['image_tool']='unknown'
    mismatch=not isinstance(declared,str) or os.path.normcase(os.path.normpath(declared))!=os.path.normcase(str(source))
    if mismatch or result.get('image_status')!='generated':
        corrected['recovery_note']='图片按本轮实际文件交接；模型路径或状态仅保留为原始说明，未重新生成。'
    review=corrected.get('image_review') or {}
    status='needs_review' if review.get('state')=='needs_review' else 'ready'
    issues=list(review.get('issues',[]))
    receipt=dict(contract=CONTRACT,protocol_version=1,batch_id=batch['id'],draft_id=batch['draft_id'],
                 batch_request_sha256=batch['request_sha'],round_id=record['id'],request_sha256=record['request_sha'],
                 slot_id=record['slot_id'],session_id=session,executor_id=record['id'],
                 source=str(source),declared_image_path=declared,result=corrected,
                 attempt=dict(attempt=attempt_no,round_id=record['id'],request_sha256=record['request_sha'],session_id=session,
                              output=output.relative_to(root).as_posix(),sha256=digest,**info,status=status,
                              issues=issues,tool=corrected.get('image_tool'),model=None,created_at=datetime.now(timezone.utc).isoformat()))
    directory=root/'rounds'/f"{record['ordinal']:04d}-image";path=directory/'image-receipt.json'
    if path.exists():
        existing=json.loads(path.read_text(encoding='utf-8'))
        receipt_identity(jobs,record,existing)
        if existing['attempt']['sha256']!=digest:raise ValueError('本轮已有另一交接回执，拒绝覆盖。')
        receipt=existing;corrected=receipt['result']
    else:write_json(path,receipt)
    publish(root,batch,receipt)
    corrected={**corrected,'image_receipt':path.relative_to(root).as_posix(),'image_receipt_sha256':sha(path)}
    return corrected


def pending_orphan(jobs,key,generated_root):
    """Do not charge for a new request while a previous valid file awaits local handoff."""
    batch=jobs.batch(key);root=jobs.directory(key)
    if not batch['session_id']:return None
    allowed=(generated_root/batch['session_id']).resolve()
    if not allowed.is_relative_to(generated_root.resolve()):raise ValueError('生成会话目录越界。')
    received={v['round_id'] for v in jobs.library.query('SELECT round_id FROM codex_image_candidates WHERE batch_id=?',(key,))}
    unresolved=[r for r in jobs.rounds(key) if r['kind']=='image' and r['state'] not in ('queued','running') and r['id'] not in received]
    if not unresolved:return None
    # The +/-2s legacy window can overlap a subsequent successful round.
    # Only validated receipts may establish that a source already belongs elsewhere.
    claimed=set()
    accepted=jobs.library.query('''SELECT r.*,COALESCE(m.value,r.result) AS accepted_result
        FROM codex_rounds r JOIN codex_batches b ON b.id=r.batch_id
        JOIN codex_image_candidates v ON v.round_id=r.id
        LEFT JOIN app_meta m ON m.key='codex_recovered_image:'||r.id
        WHERE b.session_id=?''',(batch['session_id'],))
    for record in accepted:
        try:
            result=json.loads(record['accepted_result']);receive(jobs,record,result)
            receipt=json.loads(local(jobs.directory(record['batch_id']),result['image_receipt']).read_text(encoding='utf-8'))
            source=Path(receipt['source']).resolve()
            if source.is_relative_to(allowed) and source.is_file() and sha(source)==result['image_sha256']:claimed.add(str(source))
        except (OSError,KeyError,ValueError,TypeError):continue
    for record in unresolved:
        directory=root/'rounds'/f"{record['ordinal']:04d}-image"
        try:
            process=json.loads((directory/'process.json').read_text(encoding='utf-8'))
            start=json.loads((directory/'started.json').read_text(encoding='utf-8'))['started_epoch']
            if process.get('session_id')!=batch['session_id']:continue
            checkpoint=json.loads((directory/'image-checkpoint.json').read_text(encoding='utf-8')) if (directory/'image-checkpoint.json').exists() else {}
            before=set(checkpoint.get('before',[]));end=start+process['elapsed_seconds']
            for file in allowed.rglob('*'):
                if not file.is_file() or file.suffix.lower() not in EXTENSIONS:continue
                path=file.resolve()
                if not path.is_relative_to(allowed):raise ValueError('生成文件路径越界。')
                if str(path) not in before and str(path) not in claimed and start-2<=path.stat().st_mtime<=end+2:
                    image_info(path);return record
        except (OSError,KeyError,ValueError):continue
    return None


def receipt_identity(jobs,record,receipt):
    batch=jobs.batch(record['batch_id']);root=jobs.directory(batch['id'])
    for key,value in dict(contract=CONTRACT,protocol_version=1,batch_id=batch['id'],draft_id=batch['draft_id'],
                          batch_request_sha256=batch['request_sha'],round_id=record['id'],request_sha256=record['request_sha'],
                          slot_id=record['slot_id'],session_id=batch['session_id'],executor_id=record['id']).items():
        if receipt.get(key)!=value:raise ValueError('图片交接回执身份不符：'+key)
    if any(receipt['attempt'].get(k)!=v for k,v in dict(round_id=record['id'],request_sha256=record['request_sha'],session_id=batch['session_id']).items()):
        raise ValueError('图片交接尝试身份不符。')
    return batch,root


def receive(jobs,record,result):
    """Independent consumer verifies the program-owned receipt and all published files."""
    batch=jobs.batch(record['batch_id']);root=jobs.directory(batch['id'])
    if sha(root/'request.json')!=batch['request_sha']:raise ValueError('任务包请求哈希变化。')
    from .skill_jobs import verify_image
    request=json.loads(record['request'])
    for item in request['references']+([request['target']] if request['target'] else []):
        verify_image(local(root,item['path']),item['sha256'])
    path=local(root,result.get('image_receipt',''))
    expected=root/'rounds'/f"{record['ordinal']:04d}-image"/'image-receipt.json'
    if path!=expected.resolve() or sha(path)!=result.get('image_receipt_sha256'):raise ValueError('图片交接回执缺失或哈希变化。')
    receipt=json.loads(path.read_text(encoding='utf-8'))
    receipt_identity(jobs,record,receipt)
    manifest=json.loads((root/'image-result.json').read_text(encoding='utf-8'));check_manifest(root,batch,manifest)
    attempt=next((a for i in manifest['items'] if i['slot_id']==record['slot_id'] for a in i['attempts'] if a['round_id']==record['id']),None)
    if attempt!=receipt['attempt']:raise ValueError('图片交接清单与回执不一致。')
    for field,value in receipt['result'].items():
        if result.get(field)!=value:raise ValueError('图片交接结果变化：'+field)
    if local(root,attempt['output'])!=Path(result['saved_image']).resolve():raise ValueError('图片交接路径不一致。')


def resume_receipt(jobs,record):
    root=jobs.directory(record['batch_id']);path=root/'rounds'/f"{record['ordinal']:04d}-image"/'image-receipt.json'
    receipt=json.loads(path.read_text(encoding='utf-8'))
    receipt_identity(jobs,record,receipt)
    result={**receipt['result'],'image_receipt':path.relative_to(root).as_posix(),'image_receipt_sha256':sha(path)}
    publish(root,jobs.batch(record['batch_id']),receipt)
    receive(jobs,record,result)
    return result
