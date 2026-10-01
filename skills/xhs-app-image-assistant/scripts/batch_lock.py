"""Batch-scoped exclusive ownership; no expiry and no automatic recovery."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4


def execute(action, directory, owner, *, confirmed_stopped=False, candidate=None):
    directory=Path(directory).resolve(); lock=directory/'execution.lock'
    if not owner or len(owner)>200: raise ValueError('需要非空执行者标识')
    if lock.is_symlink(): raise ValueError('执行锁不能是符号链接')
    request=directory/'request.json'
    digest=hashlib.sha256(request.read_bytes()).hexdigest()
    value={'owner':owner,'request_sha256':digest,'created_at':datetime.now(timezone.utc).isoformat()}
    if action=='acquire':
        with lock.open('x',encoding='utf-8') as stream:
            json.dump(value,stream,ensure_ascii=False);stream.flush();os.fsync(stream.fileno())
        return value
    current=json.loads(lock.read_text(encoding='utf-8'))
    if current['owner']!=owner or current['request_sha256']!=digest:raise ValueError('锁拥有者或请求哈希不符')
    if action=='publish':
        result=json.loads(Path(candidate).read_text(encoding='utf-8'))
        req=json.loads(request.read_text(encoding='utf-8'))
        if any(result.get(k)!=req[k] for k in ('batch_id','draft_id','protocol_version')) or result.get('request_sha256')!=digest:
            raise ValueError('结果与请求不符')
        result['executor_id']=owner
        temporary=directory/('result-'+uuid4().hex+'.tmp')
        with temporary.open('x',encoding='utf-8') as stream:
            json.dump(result,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
        if json.loads(lock.read_text(encoding='utf-8'))!=current:raise ValueError('锁已变化，禁止发布')
        temporary.replace(directory/'result.json')
        return {'published':True}
    if action=='recover' and not confirmed_stopped:raise ValueError('恢复前必须确认旧执行者已停止')
    if action not in ('release','recover'):raise ValueError('未知操作')
    # Preserve evidence. Another executor may only acquire after this rename.
    lock.rename(directory/('execution-'+uuid4().hex+'.released.json'))
    return {'released':True,'owner':owner}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['acquire','publish','release','recover'])
    parser.add_argument('directory');parser.add_argument('--owner',required=True)
    parser.add_argument('--confirmed-stopped',action='store_true');parser.add_argument('--candidate')
    args=parser.parse_args()
    print(json.dumps(execute(args.action,args.directory,args.owner,confirmed_stopped=args.confirmed_stopped,candidate=args.candidate),ensure_ascii=False))
