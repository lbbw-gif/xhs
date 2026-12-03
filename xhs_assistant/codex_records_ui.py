"""Internal diagnostic readers for saved CLI results; no user-facing record viewer."""
import json
from pathlib import Path

from .codex_runtime import is_transport_notice


def read(path):
    try:
        with path.open('rb') as stream:
            raw=stream.read(4_000_001)
        return raw[:4_000_000].decode('utf-8-sig',errors='replace')+('\n[显示已截断，请打开原文件查看]' if len(raw)>4_000_000 else '')
    except OSError:return ''


def obj(path):
    try:return json.loads(read(path))
    except ValueError:return {}


def legacy_input_note(directory):
    """Explain a recognized old misclassification without rewriting the record."""
    directory=Path(directory);request=obj(directory/'request.json');result=obj(directory/'result.json');process=obj(directory/'process.json')
    if not all(isinstance(v,dict) for v in (request,result,process)):return ''
    if (process.get('state')!='failed' or process.get('exit_code')!=0 or request.get('kind')!='image'
            or result.get('image_status')!='unavailable' or result.get('image_path') is not None or result.get('image_tool') is not None
            or not isinstance(result.get('image_error'),str) or not result['image_error'].strip()):return ''
    if any(result.get(f)!=request.get(f) or f not in request for f in ('batch_id','round_id','request_sha256','kind','slot_id')):return ''
    if process.get('round_id')!=request['round_id'] or process.get('batch_id')!=request['batch_id']:return ''
    completed=False;notice=False
    for line in read(directory/'events.jsonl').splitlines():
        try:event=json.loads(line)
        except ValueError:continue
        if not isinstance(event,dict):continue
        if event.get('type')=='turn.completed':completed=True
        item=event.get('item',{})
        if event.get('type') in ('error','turn.failed') or (event.get('type')=='item.completed' and isinstance(item,dict) and item.get('type')=='error'):
            if not is_transport_notice(event):return ''
            notice=True
    return result['image_error'].strip() if notice and completed else ''


def round_view(directory):
    """Only public CLI messages; no hidden reasoning or unrelated Codex session reads."""
    request=obj(directory/'request.json');launch=obj(directory/'launch.json');process=obj(directory/'process.json')
    conversation=['软件 → Codex CLI',read(directory/'prompt.txt') or '发送内容尚未保存。']
    attachments=['本轮附图（按发送顺序）']
    for item in launch.get('attached',[]):
        attachments.append(f"{item.get('role','target')} · {item.get('path','')}\nSHA-256: {item.get('sha256','未知')}")
    conversation.extend(['\n'.join(attachments),'Codex CLI → 软件'])
    usage={}
    for line in read(directory/'events.jsonl').splitlines():
        try:event=json.loads(line)
        except ValueError:continue
        if not isinstance(event,dict):continue
        item=event.get('item',{})
        if not isinstance(item,dict):item={}
        if event.get('type')=='item.completed' and item.get('type')=='agent_message':
            message=item.get('text','')
            try:
                result=json.loads(message)
                if isinstance(result,dict):
                    message='\n'.join(f'{label}：{result[field]}' for field,label in (
                        ('title','标题'),('body','正文'),('topics','话题'),('feedback_applied','落实说明'),
                        ('creative_plan','创作改写摘要'),
                        ('image_status','图片状态'),('image_path','图片路径'),('image_error','图片说明')) if result.get(field) is not None)
            except (ValueError,TypeError):pass
            conversation.append(message)
        elif event.get('type') in ('error','turn.failed'):
            conversation.append(('连接恢复过程（非最终结论）：' if is_transport_notice(event) else '错误：')+json.dumps(event.get('error',event.get('message',event)),ensure_ascii=False))
        if event.get('type')=='turn.completed':usage=event.get('usage') or {}
    checked=obj(directory/'validated-result.json')
    reported=checked or obj(directory/'result.json')
    if isinstance(reported,dict) and isinstance(reported.get('image_review'),dict):
        conversation.append('生成后检查（模型报告，仍需人工核对）：\n'+json.dumps(reported['image_review'],ensure_ascii=False,indent=2))
    warnings=checked.get('handoff_warnings') if isinstance(checked,dict) else None
    if isinstance(warnings,list):
        messages=[warning for warning in warnings if isinstance(warning,str) and warning.strip()]
        if messages:
            conversation.append('本地图片交接：\n'+'\n'.join(messages))
    if process.get('error'):conversation.append(('暂未生成图片／待补充信息：' if process.get('state')=='needs_input' else '软件校验 / 收尾：')+process['error'])
    recovered=obj(directory/'handoff-recovery.json')
    if recovered.get('state')=='awaiting_review':conversation.append('图片交接已恢复为待审核候选；没有重新生成。原轮次日志保持原状。')
    if not (directory/'process.json').exists():conversation.append('本轮尚未收尾；点击刷新查看已保存的消息。')
    total=usage.get('input_tokens');cached=usage.get('cached_input_tokens')
    state='待补充信息（未生成图片）' if process.get('state')=='needs_input' else process.get('state','处理中 / 未收尾')
    note=legacy_input_note(directory)
    if note:
        state='原记录为失败；实际返回需补充信息（未生成图片）'
        conversation.append('旧记录只读说明：连接恢复后已经返回完整答复。'+note+' 原失败记录保持不变，没有补发任务或接收候选。')
    summary=f"会话：{process.get('session_id') or launch.get('session_before') or '等待会话事件'}\n本轮：{request.get('kind','未知')} · {state}"
    shared=launch.get('shared_session',{})
    if shared and not shared.get('legacy',True):
        limit=shared.get('limit',5)
        position=f"{shared['position']}/{limit}" if limit else str(shared['position'])
        summary+=f"\n共用会话第 {position} 篇 · 通用规则"+('本轮发送' if shared.get('include_rules') else '沿用首轮')
    if isinstance(total,int) and isinstance(cached,int):
        summary+=f"\n输入 {total:,} · 缓存命中 {cached:,}（{cached/max(1,total):.1%}） · 输出 {usage.get('output_tokens','未知')} token"
    else:summary+='\n用量：CLI 尚未返回，无法计算缓存命中。'
    summary+='\n这是软件保存的发送内容和公开回复；CLI 事件可能不包含工具调用详情。查看或刷新不会请求 AI。'
    return dict(summary=summary,chat='\n\n'.join(conversation),input=read(directory/'prompt.txt'),
                details='启动参数 / 附图\n'+read(directory/'launch.json')+'\n进程结果\n'+read(directory/'process.json')+
                '\n本地图片校验\n'+read(directory/'validated-result.json')+'\n图片交接回执\n'+read(directory/'image-receipt.json')+'\n交接恢复\n'+read(directory/'handoff-recovery.json')+'\n原始返回\n'+read(directory/'result.json')+
                '\n事件流\n'+read(directory/'events.jsonl')+'\n标准错误\n'+read(directory/'stderr.txt'))
