"""Bounded, user-initiated Codex CLI turns. Never restores or retries a process."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from uuid import UUID

from PIL import Image
from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, QLockFile, Signal

from .codex_jobs import CodexJobs, CodexResubmitRequired
from .library import sha
from .storage import write_json


DEFAULTS = dict(codex='', model='gpt-6.1-sol', effort='low', copy_timeout=180, image_timeout=600)


class ImageNeedsInput(ValueError):
    """The validated response explicitly declined image generation pending input."""


def is_transport_notice(event):
    """Only recognized CLI reconnect/fallback notices may be superseded by completion."""
    item=event.get('item',{})
    message=(item.get('message','') if event.get('type')=='item.completed' and isinstance(item,dict) and item.get('type')=='error'
             else event.get('message','') if event.get('type')=='error' else '')
    return isinstance(message,str) and (bool(re.fullmatch(r'Reconnecting\.\.\. \d+/\d+ \(stream disconnected before completion: .+\)',message))
            or message.startswith('Falling back from WebSockets to HTTPS transport. stream disconnected before completion: '))


def settings(library):
    raw = library.db.get('codex_settings')
    value = {**DEFAULTS, **(json.loads(raw) if raw else {})}
    if not value['codex']:
        found = shutil.which('codex.exe') or shutil.which('codex')
        # npm shim cannot be launched directly by QProcess on Windows.
        native = Path.home()/'AppData/Roaming/npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/codex/codex.exe'
        value['codex'] = str(native) if native.is_file() else (found if found and Path(found).suffix.lower()=='.exe' else '')
        if not value['codex']:
            bundled = list((Path.home()/'AppData/Local/OpenAI/Codex/bin').glob('*/codex.EXE'))
            if bundled: value['codex'] = str(max(bundled,key=lambda p:p.stat().st_mtime))
    return value


def validate_settings(value):
    if not value.get('model', '').strip() or value.get('effort') not in ('low','medium','high','xhigh'):
        raise ValueError('请设置模型与推理强度。')
    for field, low, high in (('copy_timeout',30,600),('image_timeout',60,1800)):
        if type(value.get(field)) is not int or not low <= value[field] <= high:
            raise ValueError('文案限时30–600秒，图片限时60–1800秒。')


def describe_cli_error(values,stderr,code,model):
    """Translate terminal CLI evidence without guessing, changing models, or retrying."""
    def flatten(value,depth=0):
        if depth>5:return []
        if isinstance(value,str):
            try:parsed=json.loads(value)
            except ValueError:return [value]
            return flatten(parsed,depth+1) if isinstance(parsed,(dict,list)) else [value]
        if isinstance(value,dict):
            return [part for field in ('code','type','status','message','error') if field in value for part in flatten(value[field],depth+1)]
        if isinstance(value,list):return [part for item in value for part in flatten(item,depth+1)]
        return [str(value)]
    parts=list(dict.fromkeys(part.strip() for value in values for part in flatten(value) if part.strip()))
    detail=' | '.join(parts) if parts else stderr.strip()[-1600:]
    detail=re.sub(r'(?i)Bearer\s+[A-Za-z0-9._~+/-]+','Bearer [已隐藏]',detail)
    detail=re.sub(r'sk-[A-Za-z0-9_-]{8,}','[已隐藏]',detail)
    lower=detail.lower()
    if 'model_not_found' in lower or ('model' in lower and any(v in lower for v in ('not supported','does not exist','not available'))):
        return f'当前登录方式或账号不支持模型“{model}”。请在“Codex 设置”中选择可用模型或检查名称；未自动换模型或重试。'
    if any(v in lower for v in ('unauthorized','authentication','invalid_api_key','401')):
        return 'Codex 登录失效或未登录，请检查本机 Codex 登录状态；未自动重试。'
    if any(v in lower for v in ('rate_limit','insufficient_quota','429')):
        return 'Codex 额度不足或请求受限，请检查账号额度后手动重试。'
    if any(v in lower for v in ('websocket','stream disconnected','reconnecting','response.completed')):
        return '接收结果时连接中断，未取得可校验的完整结果。请检查连接后手动再试；软件未重新发起任务。'
    if any(v in lower for v in ('certificate','connection','connect error','tls','proxy','network')):
        return 'Codex 连接失败，请检查网络、代理或证书。'+(detail[:240] if detail else '')
    if detail:return f'Codex 请求失败（退出码 {code}）：'+detail[:360]
    return f'Codex 异常退出（退出码 {code}），未返回错误详情；请查看本轮日志。'


def attached_images(payload):
    return payload['references']+([payload['target']] if payload['target'] else [])


_IMAGE_ROLES = {'product':'商品参考图','wearing':'佩戴参考图','model':'指定模特图（仅人物外观）'}
_IMAGE_GUIDANCE_RULE = ('image_guidance 是用户为本轮 target 预先填写的指导，只用于这张图。'
                        '按指导做明确要求的局部调整，其余部分沿用本轮创作设置和默认保留规则。'
                        '保持商品参考的准确性及原图的人脸露出范围。与本轮重做意见 feedback 冲突时，以 feedback 为准。'
                        '把实际要做的调整写入本轮图像工具指令。')
_IMAGE_ROUND_FLOW = '''看完本轮附图，把商品替换、必做创作变化和保留项直接写入同一次图像工具调用。
以当前 target 原图为准，保留人脸露出范围，原图被遮挡或在画外的脸部继续遮挡或留在画外。原图未露五官就保持不露脸；只露半脸、侧脸或局部时，只呈现原图可见的部位，不补全另一侧或缺失的五官。全脸可见时，按本轮人物选项保留或替换可见外观。
拍摄档位允许调整姿势、朝向、机位或景别时，也要维持这个露出范围。不要为了沿用身份、换模特、展示耳饰或匹配上传照而让人物转向镜头、移开遮挡或扩大取景来露出更多人脸。上传模特图只提供原图可见部位的外观，不提供露脸角度、姿势、穿搭或构图。把本轮原图具体可见和需继续遮住的部位写进图像工具指令。
方案只写进工具指令，不另外发送进度消息、方案草稿或附图复述。
出图后直接返回规定的交接 JSON：当本轮启用了拍摄、背景或人物创作变化时，在 creative_plan 中简明记录本次实际写入图像工具的机位变化、逐项背景／元素改写，以及清晰人脸的逐人／跨格换脸或上传模特替换要点与露脸维持情况（只记录本轮适用内容，不超过 300 字）；未启用创作变化时填 null。不要为了自检重新读取、展示或分析成图，不返回附图观察或质量判断。旧会话中的生成后检查规则本轮停用。
'''


def _is_reshoot(payload):
    options = payload.get('image_creative')
    return bool(options and (options.get('camera') or options.get('background')))


def schema(image_count=None,kind=None):
    if kind == 'reference':
        props = {field: {'type': 'string'} for field in ('batch_id', 'round_id', 'request_sha256', 'kind')}
        props.update(slot_id={'type': 'null'}, product_images={'type': 'array', 'items': {'type': 'integer'},
                      'minItems': 1, 'maxItems': 2}, wearing_image={'type': ['integer', 'null']},
                     visual_observations={'type': 'array', 'items': {'type': 'string'},
                                          'minItems': image_count, 'maxItems': image_count})
        return {'type': 'object', 'properties': props, 'required': list(props), 'additionalProperties': False}
    props = {f:dict(type='string') for f in ('batch_id','round_id','request_sha256','kind','title','body','topics','feedback_applied')}
    props['slot_id'] = dict(type=['string','null'])
    if kind != 'image':
        props['visual_observations'] = dict(type='array',items=dict(type='string'))
        if image_count is not None:
            props['visual_observations'].update(minItems=image_count,maxItems=image_count,
                description=f'按本轮附图顺序逐张返回，必须恰好 {image_count} 条非空观察；每条只对应一张，禁止合并多图。')
    else:
        props['creative_plan'] = dict(type=['string', 'null'])
    props['image_status'] = dict(type='string',enum=['not_requested','generated','unavailable','failed'])
    for field in ('image_path','image_tool','image_error'):
        props[field] = dict(type=['string','null'])
    return dict(type='object',properties=props,required=list(props),additionalProperties=False)


def command(config, root, directory, session, paths, image):
    args = [config['codex'],'--no-daemon','-a','never','-s','workspace-write','-C',str(root),'exec']
    if session:
        UUID(session); args.append('resume')
    args += ['--ignore-user-config','--skip-git-repo-check','--json',
             '--enable' if image else '--disable','image_generation']
    for feature in ('plugins','memories','multi_agent','computer_use','browser_use','shell_tool','unified_exec','apps','unbounded_connection_retries'):
        args += ['--disable',feature]
    args += ['-c','model_provider="openai"','-c','model_reasoning_effort='+json.dumps(config['effort']),
             '-c','web_search="disabled"','-c','project_doc_max_bytes=0','--model',config['model'],
             '--output-schema',str(directory/'schema.json'),'-o',str(directory/'result.json')]
    for path in paths: args += ['--image',str(path)]
    if session: args.append(session)
    return args + ['-']


def prompt(payload, root):
    if payload['kind'] == 'reference':
        product = payload['product']
        identity = {key: payload[key] for key in ('batch_id', 'round_id', 'request_sha256', 'kind', 'slot_id')}
        return ('这是商品参考图筛选。只观察本轮按顺序附上的图库图片，输出 JSON，不生成图片、不调用工具。'
                '选择一张最清楚展示指定商品外形、结构和颜色的图片。如果另一张清楚展示必要的背面、耳扣或结构，'
                '可以再选一张。若有同款、能看清佩戴位置、连接及比例的图片，另选一张佩戴参考。'
                '不要选择重复图片、其他款式、难以辨认的远景或纯文字图。没有可信佩戴图时 wearing_image 填 null。'
                '若一张清晰佩戴图已经足以展示商品外观且没有独立细节图，可以列为商品参考一次。'
                'product_images 和 wearing_image 使用从 1 开始的附图序号，不能重复。'
                'visual_observations 按附图逐张简述所见，用实际画面判断，不依据旧会话。\n'
                + json.dumps({'identity': identity, 'product': product['name'],
                              'external_id': product['external_id'], 'count': len(payload['references'])}, ensure_ascii=False))
    policy = '''你在处理小红书助手中用户主动发起的一轮任务。只使用本轮 JSON 与附图，不读取其他任务、配置或凭据。
禁止使用 shell、浏览器、连接器、子代理、外部 API。遵守指定 JSON Schema；所有身份字段逐字返回。
只完成本轮，不自动进入下一阶段，不等待用户在此会话确认。不编造商品材质、功效、价格。
附图按 references 顺序提供商品/佩戴参考，然后提供 target（如有）。
'''
    attached=attached_images(payload)
    policy+=f'本轮实际附图共 {len(attached)} 张。\n'
    if payload['kind']=='copy':
        policy+=f'visual_observations 必须恰好 {len(attached)} 条，按下面编号逐张对应。\n'
    for i,item in enumerate(attached,1):
        role=_IMAGE_ROLES.get(item.get('role'),'当前目标原图')
        policy+=f'附图 {i}：{role}，文件 {item["path"]}。\n'
    if payload['kind'] == 'copy':
        from .content_policies import COPY_POLICY
        from .title_policy import RULE as TITLE_RULE
        policy += f'''本轮只改文案，禁止生成图片。image_status=not_requested，image_path/image_tool/image_error=null。
有 candidate 时以候选为基础落实 feedback，否则以 values 为基础改写。仅改 fields 指定字段；其余字段逐字返回 values。
标题长度上限 20（{TITLE_RULE}）。优先依据原始商品参考图判断外观，结合商品标题（过滤引流词）落实统一规则。feedback_applied 简述落实情况。
'''
        policy+='\n'+COPY_POLICY+'\n'
        if 'topics' in payload['fields']:
            from .content_policies import TOPIC_POLICY
            policy+='\n'+TOPIC_POLICY+'\n'
    else:
        reshoot = _is_reshoot(payload)
        base_mode = (
            '以 target 最初原图为风格与构图参考、结合商品参考图重新生成一张全新实拍成片，按本轮图片创作设置、instructions 和 feedback 执行；商品参考图决定商品外观与结构。'
            if reshoot else
            '以 target 原图为编辑基础，按 instructions 和 feedback 修改；商品参考图决定商品外观与结构。'
        )
        policy += (
            'values 是本轮的文案快照，原样返回 title/body/topics。仅按本轮图片要求处理图片，仅调用原生 image_gen/image_generation 一次。\n'
            + base_mode + '\n'
            '无商品的手动笔记按指令编辑 target。不得用绘图代码代替，不重试或二次调用。\n'
            '成功 image_status=generated，image_tool 填实际工具名；image_path 仅在工具明确返回真实路径时填写，否则填 null，禁止猜测或手写随机文件名。\n'
            '无工具用 unavailable，失败用 failed 并说明 image_error，不编造路径。允许的隔离参考文件如下：\n'
        )
        if not payload.get('image_creative'):
            policy+='普通轮次保留原图人物、姿态、服装、背景、构图和光照，只修改目标商品及必要局部衔接，并清理可见水印和品牌标识。这些锁定属于默认局部修图规则。若轮次带有 image_creative 创作设置（包括拍摄、背景非不变，或人物选择生成新模特／使用上传模特，即 person 为 new／uploaded），以该轮创作规则覆盖相应锁定，包括换人时的原人物身份与面部像素。\n'
        if reshoot:
            policy+='本轮 target 是未经本应用 AI 修改的最初原图。重做仍从该原图结合参考、本轮创作设置和 feedback 重新生成，不在先前 AI 成品上累计修改。即使会话历史中有成品，也不能把它作为输入底图；图像工具支持文件路径引用时，明确使用本轮 target 和 references 的路径，不用最近生成图代替。\n'
        else:
            policy+='本轮 target 是未经本应用 AI 修改的最初底图。重做仍从该原图结合参考和 feedback 重新编辑，不在先前 AI 成品上累计修改。即使会话历史中有成品，也不能把它作为编辑底图；图像工具支持文件路径引用时，明确使用本轮 target 和 references 的路径，不用最近生成图代替。\n'
        policy += '''本轮工具只调用一次；如果工具输出没有路径，保留真实工具名并说明缺失，由软件核验本轮会话的新文件，不得重试。
'''
        if not payload.get('manual'):
            from .content_policies import IMAGE_POLICY, creative_image_policy
            options=payload.get('image_creative')
            policy+='\n'+(creative_image_policy(options,payload['source_display_size']) if options else IMAGE_POLICY)+'\n'
        if payload.get('image_guidance'):
            policy+='\n'+_IMAGE_GUIDANCE_RULE+'\n'
        policy+='\n'+_IMAGE_ROUND_FLOW
        policy += '\n'.join(str(root/item['path']) for item in payload['references']+[payload['target']])
    return policy+'\n本轮输入：\n'+json.dumps(payload,ensure_ascii=False,indent=2)


def session_prompt(payload,root,include_rules,limit=5):
    """Seed shared policies once, then append only the current task's explicit inputs."""
    prefix=''
    if include_rules:
        sections=[]
        for kind in ('copy','image'):
            sample={**payload,'kind':kind,'fields':['title','body','topics']}
            sample.pop('image_creative',None)
            sample.pop('image_guidance',None)
            rules=prompt(sample,root).split('\n本轮输入：\n',1)[0]
            # Attachment counts, IDs and file paths belong only to this round's message.
            rules='\n'.join(line for line in rules.splitlines() if not (
                line.startswith(('本轮实际附图共', 'visual_observations 必须恰好'))
                or re.match(r'附图 \d+：',line) or line.startswith(str(root))))
            sections.append(('文案阶段规则' if kind=='copy' else '图片阶段规则')+'\n'+rules)
        scope = '最多五篇不同笔记' if limit else '不同笔记'
        prefix=(f'本会话供{scope}复用以下通用规则。按每轮 kind 选择对应阶段，不能同时执行两个阶段。\n'
                '商品、原文、附图和用户特殊要求以每轮新输入为准；禁止串用历史其他笔记的资料和成品。\n'
                +'\n\n'.join(sections)+'\n\n')
    current={k:v for k,v in payload.items() if k!='prompts'}
    options = payload.get('image_creative') or {}
    reshoot = payload['kind']=='image' and _is_reshoot(payload)
    if payload['kind']=='copy':
        from .title_policy import RULE as TITLE_RULE
        phase=f'本轮只改 fields 指定文案字段，禁止出图。标题长度上限 20（{TITLE_RULE}）。'
    elif reshoot:
        phase=('本轮以最初 target 原图为风格与构图参考、结合商品参考重新生成指定槽位的一张全新实拍成片（非局部修图，覆盖默认局部修图锁定，包括换人时对原人物身份与面部像素的锁定），文案逐字保留；不在历史成品上累计修改；原生图像工具最多调用一次，不重试。'
               'image_path 只填工具明确返回的真实路径，否则填 null，禁止猜测文件名；程序负责实际文件归档和交接清单。'
               '逐图指导只读取本轮的 image_guidance，缺少该字段时沿用本轮创作设置。')
    elif payload['kind']=='image' and options.get('person') in ('new', 'uploaded'):
        phase=('本轮单独换人，以指定槽位的最初 target 原图处理商品替换及所选人物方案。锁定原机位、构图、背景与主体发型穿搭，覆盖对原人物身份与面部像素的默认锁定。'
               '文案逐字保留，不在历史成品上累计修改，原生图像工具最多调用一次，不重试。'
               'image_path 只填工具明确返回的真实路径，否则填 null，禁止猜测文件名；程序负责实际文件归档和交接清单。'
               '逐图指导只读取本轮的 image_guidance，缺少该字段时沿用本轮创作设置。')
    else:
        phase=('本轮只编辑指定 target 一张图，文案逐字保留；使用最初原图，不在历史成品上累计修改；原生图像工具最多调用一次，不重试。'
               'image_path 只填工具明确返回的真实路径，否则填 null，禁止猜测文件名；程序负责实际文件归档和交接清单。'
               '逐图指导只读取本轮的 image_guidance，缺少该字段时沿用本轮常规规则。')
    if payload['kind']=='copy':
        from .content_policies import COPY_POLICY
        phase+='\n'+COPY_POLICY
        if 'topics' in payload['fields']:
            from .content_policies import TOPIC_POLICY
            phase+='\n'+TOPIC_POLICY
    elif not payload.get('manual'):
        if options:
            from .content_policies import creative_image_policy
            phase+='\n'+creative_image_policy(options,payload['source_display_size'])
        else:
            phase+='\n本轮按商品和佩戴参考确认替换位置后直接编辑，仅处理商品、必要衔接和可见标识清理。原图人物、姿态、背景、取景和光线保持，历史轮次创作设置不适用于本轮。'
    if payload['kind']=='image' and payload.get('image_guidance'):
        phase+='\n'+_IMAGE_GUIDANCE_RULE
    if payload['kind']=='image' and not include_rules:
        phase+='\n'+_IMAGE_ROUND_FLOW
    note=('继续本会话的共用规则。现在只处理下面这个任务包与轮次；相同 batch_id 为反馈/后续轮次，'
          '不同 batch_id 是独立任务，商品和图片必须重新以本轮输入为准。\n'+phase+'\n')
    attached=attached_images(payload)
    note+=f'本轮实际附图共 {len(attached)} 张。\n'
    if payload['kind']=='copy':
        note+=f'visual_observations 恰好 {len(attached)} 条，按编号逐张对应。\n'
    for i,item in enumerate(attached,1):
        role=_IMAGE_ROLES.get(item.get('role'),'当前目标原图')
        note+=f'附图 {i}：{role}，绝对路径 {root/item["path"]}\n'
    return prefix+note+'\n本轮输入：\n'+json.dumps(current,ensure_ascii=False,indent=2)


class CodexRuntime(QObject):
    changed = Signal()
    completed = Signal(object)
    reference_ready = Signal()

    def __init__(self, library, parent=None, *, command_override=None, generated_root=None):
        super().__init__(parent)
        self.jobs = CodexJobs(library)
        self.override = command_override
        self.generated_root = Path(generated_root) if generated_root else Path(os.environ.get('CODEX_HOME',str(Path.home()/'.codex')))/'generated_images'
        self.process = None
        self.record = None
        self.reason = ''
        self.lock = None
        self.timer = QTimer(self); self.timer.setInterval(200); self.timer.timeout.connect(self.tick)

    @property
    def running(self): return self.record is not None

    @property
    def elapsed(self): return int(time.monotonic()-self.started) if self.running else 0

    def start(self, batch_id, kind, **kwargs):
        if self.running: raise ValueError('Codex 正在处理，请先等待或停止。')
        self.after_reference = None
        try:
            batch = self.jobs.batch(batch_id)
            if kind in ('copy', 'image') and json.loads(batch['request']).get('reference_candidates'):
                from .qianfan_products import selected
                if not selected(self.jobs.library, batch['product_id']):
                    detail, current = self.jobs.compatible(batch)
                    kwargs.setdefault('expected', dict(copy=current['revision'], image=detail['draft']['revision']))
                    self.after_reference = (kind, kwargs)
                    reference = {key: kwargs[key] for key in ('expected_config', 'parallel', 'daily_day') if key in kwargs}
                    allow_unconfirmed_copy = bool(kwargs.get('allow_unconfirmed_copy'))
                    reference['allow_unconfirmed_copy'] = allow_unconfirmed_copy
                    reference['expected'] = {**kwargs['expected'], 'for_image': kind == 'image',
                                             'allow_unconfirmed_copy': allow_unconfirmed_copy}
                    return self._start(batch_id, 'reference', **reference)
            return self._start(batch_id, kind, **kwargs)
        except (ValueError, OSError) as exc:
            self.after_reference = None
            from .codex_sessions import SessionDeferred
            if not isinstance(exc,SessionDeferred):
                self.jobs.release_unused_session(batch_id)
            raise

    def _start(self, batch_id, kind, **kwargs):
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1' and not self.override:
            raise ValueError('离线验证禁止真实 Codex 请求。')
        config = settings(self.jobs.library); validate_settings(config)
        expected_config=kwargs.pop('expected_config',None)
        if expected_config is not None and config!=expected_config:
            raise ValueError('排队后 Codex 设置已变化，请重新提交。')
        if self.pending_handoff(batch_id):
            raise ValueError('本任务已有图片尚未完成交接，请先处理旧图。')
        if not self.override and (not Path(config['codex']).is_file() or Path(config['codex']).suffix.lower() in ('.cmd','.bat')):
            raise ValueError('未找到可直接运行的 Codex CLI，请在设置中选择 codex.exe。')
        root = self.jobs.directory(batch_id)
        lock = QLockFile(str(root/'execution.lock')); lock.setStaleLockTime(0)
        if not lock.tryLock(0): raise ValueError('这个 Codex 任务包正被其他进程占用。')
        record = None
        attempted = False
        try:
            record = self.jobs.start_round(batch_id,kind,session_config=config,**kwargs)
            self.record = record; self.lock = lock
            self.root = root
            self.directory = root/'rounds'/f"{record['ordinal']:04d}-{kind}"
            self.directory.mkdir(parents=True,exist_ok=False)
            payload = json.loads(record['request'])
            attached=attached_images(payload)
            write_json(self.directory/'request.json',payload); write_json(self.directory/'schema.json',schema(len(attached),kind))
            shared=self.jobs.shared_session(batch_id)
            self.prompt_bytes = (prompt(payload,root) if shared['legacy'] or kind == 'reference'
                                 else session_prompt(payload,root,shared['include_rules'],shared['limit'])).encode('utf-8')
            (self.directory/'prompt.txt').write_bytes(self.prompt_bytes)
            batch = self.jobs.batch(batch_id)
            # Text also observes one target alongside actual product references.
            self.attached=attached
            args = command(config,root,self.directory,batch['session_id'],[root/i['path'] for i in attached],kind=='image')
            if self.override: args = self.override(args,self.directory,payload,batch['session_id'])
            write_json(self.directory/'launch.json',dict(args=args,attached=attached,no_retry=True,session_before=batch['session_id'],shared_session=shared))
            self.before = self.image_files(batch['session_id']) if batch['session_id'] else set()
            self.observed = []; self.buffer = b''; self.reason = ''; self.event_error = False;self.failure_messages=[];self.active_model=config['model']
            self.transport_notices=[];self.turn_completed=False
            self.pid = None
            self.started = time.monotonic(); self.started_epoch = time.time()
            self.limit = config['image_timeout' if kind=='image' else 'copy_timeout']
            if kind=='image':
                write_json(self.directory/'image-checkpoint.json',dict(round_id=record['id'],batch_id=batch_id,
                    request_sha256=record['request_sha'],session_before=batch['session_id'],
                    before=sorted(self.before),started_epoch=self.started_epoch))
            self.events = (self.directory/'events.jsonl').open('ab',buffering=0)
            self.errors = (self.directory/'stderr.txt').open('ab',buffering=0)
            environment = QProcessEnvironment.systemEnvironment()
            for name in ('OPENAI_API_KEY','CODEX_API_KEY','OPENAI_BASE_URL','OPENAI_ORGANIZATION','OPENAI_PROJECT','CODEX_THREAD_ID'):
                environment.remove(name)
            environment.insert('PYTHONUTF8','1')
            self.process = QProcess(self); self.process.setProcessEnvironment(environment); self.process.setWorkingDirectory(str(root))
            self.process.started.connect(self.on_started)
            self.process.readyReadStandardOutput.connect(self.read_stdout)
            self.process.readyReadStandardError.connect(self.read_stderr)
            self.process.finished.connect(self.finish)
            self.process.errorOccurred.connect(self.error)
            self.jobs.mark_running(record['id'])
            self.timer.start()
            attempted = True
            self.process.start(args[0],args[1:])
            self.changed.emit()
        except Exception as exc:
            self.timer.stop()
            try:
                if record:
                    self.jobs.finish_round(record['id'],error=str(exc),unstarted=not attempted,
                                           launch_day=record['launch_day'])
            finally:
                for name in ('events','errors'):
                    stream=getattr(self,name,None)
                    if stream and not stream.closed:stream.close()
                if self.process:self.process.kill();self.process.deleteLater();self.process=None
                self.record = None; self.lock = None; lock.unlock()
            raise

    def image_files(self, session):
        if not session: return set()
        return {str(p.resolve()) for p in (self.generated_root/session).rglob('*') if p.is_file()}

    def on_started(self):
        self.pid=self.process.processId()
        try:write_json(self.directory/'started.json',dict(pid=self.pid,started_epoch=self.started_epoch))
        except Exception:
            self.stop('无法保存启动记录，本轮停止。');return
        self.process.write(self.prompt_bytes); self.process.closeWriteChannel()

    def read_stdout(self):
        if not self.process: return
        data = bytes(self.process.readAllStandardOutput())
        try:self.events.write(data)
        except OSError:self.stop('事件日志写入失败，本轮停止。')
        self.buffer += data
        while b'\n' in self.buffer:
            line,self.buffer = self.buffer.split(b'\n',1)
            try: event = json.loads(line)
            except (ValueError,UnicodeDecodeError): continue
            self.accept_event(event)

    def accept_event(self,event):
        if not isinstance(event,dict):return
        if event.get('type') == 'thread.started':
            try:
                session=event['thread_id'];UUID(session)
                self.jobs.set_session(self.record['id'],session);self.observed.append(session)
            except Exception:self.stop('会话身份不匹配，已停止。')
        if event.get('type')=='turn.completed':self.turn_completed=True
        item=event.get('item',{})
        item_error=event.get('type')=='item.completed' and isinstance(item,dict) and item.get('type')=='error'
        if event.get('type') in ('turn.failed','error') or item_error:
            message=(item.get('message') if item_error else event.get('error') or event.get('message')) or event
            if is_transport_notice(event):
                if len(self.transport_notices)<8:self.transport_notices.append(message)
            else:
                self.event_error=True
                if len(self.failure_messages)<8:self.failure_messages.append(message)

    def read_stderr(self):
        if self.process:
            data=bytes(self.process.readAllStandardError())
            try:self.errors.write(data)
            except OSError:self.stop('错误日志写入失败，本轮停止。')

    def error(self, error):
        if error == QProcess.FailedToStart:
            self.reason = 'Codex 无法启动，请检查 CLI 路径。'
            self.finish(-1,QProcess.CrashExit,failed_to_start=True)

    def tick(self):
        if self.running and time.monotonic()-self.started >= self.limit: self.stop('请求超时，未自动重试。')
        self.changed.emit()

    def stop(self, reason='已停止，未自动重试。'):
        if not self.process or self.reason: return
        self.reason = reason
        pid = self.process.processId()
        if pid and os.name=='nt':
            try: subprocess.run(['taskkill','/PID',str(pid),'/T','/F'],capture_output=True,timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
            except (OSError,subprocess.TimeoutExpired): pass
        if self.process: self.process.kill()

    def validate(self, result, *, inspect_only=False):
        batch = self.jobs.batch(self.record['batch_id'])
        if not self.observed or set(self.observed) != {batch['session_id']}:
            raise ValueError('缺少本轮会话事件。')
        if self.record['kind'] != 'image':
            observations=result.get('visual_observations')
            if not isinstance(observations,list) or len(observations)!=len(self.attached) or any(not isinstance(v,str) or not v.strip() for v in observations):
                count=len(observations) if isinstance(observations,list) else 0
                detail=f'AI 附图说明不完整：本轮提供 {len(self.attached)} 张参考／目标图，返回 {count} 条说明，要求每张各一条非空说明。'
                stage='未保存参考图。' if self.record['kind']=='reference' else '文案结果尚未接收为候选；本轮不生成图片。'
                raise ValueError(detail + stage + '原始返回已保留，未自动重试。')
        request = json.loads(self.record['request'])
        for field in ('batch_id','request_sha256','kind','slot_id'):
            if result.get(field)!=request[field]:raise ValueError('返回身份不匹配：'+field)
        reported_round = result.get('round_id')
        wrong_round = reported_round != request['round_id']
        if wrong_round:
            if (self.record['kind'] != 'image' or not self.turn_completed
                    or result.get('image_status') != 'generated'
                    or not isinstance(reported_round, str) or not reported_round.strip()):
                raise ValueError('返回身份不匹配：round_id')
            checkpoint_path = self.directory / 'image-checkpoint.json'
            if not checkpoint_path.is_file():
                raise ValueError('返回身份不匹配：round_id，缺少本轮文件检查点。')
            checkpoint = json.loads(checkpoint_path.read_text(encoding='utf-8'))
            expected = dict(round_id=self.record['id'], batch_id=batch['id'],
                            request_sha256=self.record['request_sha'], started_epoch=self.started_epoch)
            if (any(checkpoint.get(key) != value for key, value in expected.items())
                    or not isinstance(checkpoint.get('before'), list)
                    or set(checkpoint['before']) != self.before
                    or checkpoint.get('session_before') not in (None, batch['session_id'])):
                raise ValueError('本轮文件检查点身份变化。')
        for item in json.loads(batch['request'])['references']+json.loads(batch['request'])['targets']+request['references']+([request['target']] if request['target'] else []):
            from .skill_jobs import safe_path, verify_image
            verify_image(safe_path(self.root,item['path']),item['sha256'])
        new = self.image_files(batch['session_id'])-self.before
        if self.record['kind']=='reference':
            if new:
                raise ValueError('选图阶段出现意外成图，参考未保存。')
        elif self.record['kind']=='copy':
            if new or result.get('image_status')!='not_requested' or result.get('image_path') is not None or result.get('image_tool') is not None or result.get('image_error') is not None:
                raise ValueError('文案阶段出现图片结果，拒绝采用。')
        else:
            if any(result.get(f)!=request['values'][f] for f in ('title','body','topics')):
                raise ValueError('图片阶段改变了已确认文案。')
            result.pop('visual_observations', None)
            result.pop('image_review', None)
            result.pop('handoff_warnings', None)
            if (result.get('image_status')=='unavailable' and result.get('image_path') is None and result.get('image_tool') is None
                    and isinstance(result.get('image_error'),str) and result['image_error'].strip() and not new):
                raise ImageNeedsInput(result['image_error'].strip())
            issues=[]
            if wrong_round:
                issues.append('Codex 回填的轮次编号有误，已按本轮执行记录核对成图。')
                result['reported_round_id'] = reported_round
                result['round_id'] = request['round_id']
            if result.get('image_status')!='generated':issues.append('模型未确认生成成功，已按本轮真实文件交接。')
            if issues:result['handoff_warnings']=issues
            from .codex_image_handoff import collect
            checked=collect(self.jobs,self.record,result,self.generated_root,self.before,self.started_epoch,
                            getattr(self,'ended_epoch',time.time()),wrong_round,inspect_only=inspect_only)
            if inspect_only:
                return
            result.clear();result.update(checked)

    def finish(self, code, status, *, failed_to_start=False):
        if not self.process: return
        self.timer.stop(); self.read_stdout(); self.read_stderr()
        if self.buffer.strip():
            try:self.accept_event(json.loads(self.buffer))
            except (ValueError,UnicodeDecodeError):pass
            self.buffer=b''
        self.events.close(); self.errors.close()
        process = self.process; self.process = None; process.deleteLater()
        record = self.record
        outcome = dict(round_id=record['id'],batch_id=record['batch_id'],kind=record['kind'],slot_id=record['slot_id'],
                       elapsed_seconds=round(time.monotonic()-self.started,3),exit_code=code,state='failed',pid=getattr(self,'pid',None),
                       session_id=self.jobs.batch(record['batch_id'])['session_id'],
                       transport_notices=self.transport_notices,turn_completed=self.turn_completed)
        result=None
        try:
            if self.reason: raise ValueError(self.reason)
            if code != 0 or self.event_error:
                with (self.directory/'stderr.txt').open('rb') as stream:
                    stream.seek(0,2);end=stream.tell();stream.seek(max(0,end-16000));stderr=stream.read().decode('utf-8',errors='replace')
                raise ValueError(describe_cli_error(self.failure_messages,stderr,code,self.active_model))
            if self.transport_notices and not self.turn_completed:
                raise ValueError(describe_cli_error(self.transport_notices,'',code,self.active_model))
            path=self.directory/'result.json'
            if not path.is_file():raise ValueError('Codex 已结束，但没有返回本轮结果文件；未接收候选，软件未重新发起任务。')
            try:result=json.loads(path.read_text(encoding='utf-8'))
            except (ValueError,UnicodeDecodeError):raise ValueError('Codex 返回结果无法解析，原始记录已保留；未接收候选，软件未重新发起任务。') from None
            self.validate(result)
            write_json(self.directory/'validated-result.json',result)
            self.jobs.finish_round(record['id'],result)
            outcome['state'] = 'succeeded'
        except Exception as exc:
            outcome['error'] = str(exc)
            if self.reason: outcome['state'] = 'stopped'
            elif isinstance(exc,ImageNeedsInput):outcome['state']='needs_input'
            try:
                self.jobs.finish_round(record['id'],result=result if isinstance(exc,ImageNeedsInput) else None,
                                       error=str(exc),state=outcome['state'],unstarted=failed_to_start,
                                       launch_day=record['launch_day'])
            except Exception as storage:
                outcome.update(state='storage_error',error=str(exc)+'；失败状态尚未保存，请重开程序核对：'+str(storage))
        finally:
            try:write_json(self.directory/'process.json',outcome)
            except OSError as error:outcome.update(state='logging_error',error='本轮记录写入失败，已停止后续：'+str(error))
            self.record = None
            if self.lock: self.lock.unlock(); self.lock = None
        if record['kind'] == 'reference' and self.after_reference:
            next_kind, options = self.after_reference
            self.after_reference = None
            if outcome['state'] == 'succeeded':
                try:
                    self._start(record['batch_id'], next_kind, **options)
                    self.reference_ready.emit()
                    return
                except (ValueError, OSError) as exc:
                    outcome.update(state='failed', error=str(exc))
            else:
                outcome['reference_failed'] = True
            outcome['kind'] = next_kind
        self.changed.emit(); self.completed.emit(outcome)

    def shutdown(self):
        if self.process:
            self.stop('程序关闭，本轮停止；未自动重试。')
            if self.process: self.process.waitForFinished(5000)
            if self.process: self.finish(-1,QProcess.CrashExit)

    def ensure_compatible_batch(self, track, draft, config, batch=None):
        if batch is None:
            batch = self.jobs.prepare(track, draft, config)
        else:
            try:
                return batch, self.jobs.compatible(batch)
            except CodexResubmitRequired:
                if self.pending_handoff(batch['id']):
                    raise ValueError('本篇有图片待接收，请先处理旧图。') from None
            batch = self.jobs.prepare(track, draft, config, preserve_copy_from=batch['id'])
        return batch, self.jobs.compatible(batch)

    def legacy_image_result(self, record, batch, root, directory, *, inspect_only=False):
        identity=record['id']
        process=json.loads((directory/'process.json').read_text(encoding='utf-8'))
        if (process.get('exit_code') != 0 or process.get('session_id') != batch['session_id']
                or record['state'] in ('stopped','interrupted') or process.get('state') == 'stopped'):
            raise ValueError('原轮次没有正常结束或会话不符，不能自动恢复。')
        events=[]
        for line in (directory/'events.jsonl').read_text(encoding='utf-8').splitlines():
            try:
                event=json.loads(line)
                if isinstance(event,dict):events.append(event)
            except ValueError:continue
        if not any(e.get('type')=='turn.completed' for e in events) or {e.get('thread_id') for e in events if e.get('type')=='thread.started'}!={batch['session_id']}:
            raise ValueError('缺少原轮次完整结束和会话事件。')
        for event in events:
            item=event.get('item',{})
            if event.get('type') in ('error','turn.failed') or (isinstance(item,dict) and item.get('type')=='error'):
                if not is_transport_notice(event):raise ValueError('原轮次有未恢复的错误，不能自动交接。')
        checkpoint_path=directory/'image-checkpoint.json'
        checkpoint=json.loads(checkpoint_path.read_text(encoding='utf-8')) if checkpoint_path.exists() else {}
        started=json.loads((directory/'started.json').read_text(encoding='utf-8'))['started_epoch']
        if checkpoint and any(checkpoint.get(k)!=v for k,v in dict(round_id=identity,batch_id=batch['id'],request_sha256=record['request_sha']).items()):
            raise ValueError('本轮文件检查点身份变化。')
        result=json.loads((directory/'result.json').read_text(encoding='utf-8'))
        if not isinstance(result, dict):
            raise ValueError('缺少有效的图片结果。')
        checker=CodexRuntime(self.jobs.library,generated_root=self.generated_root)
        checker.record=record;checker.root=root;checker.directory=directory
        checker.before=set(checkpoint.get('before',[]));checker.started_epoch=started
        checker.ended_epoch=started+process['elapsed_seconds'];checker.observed=[batch['session_id']]
        checker.turn_completed=True
        checker.attached=attached_images(json.loads(record['request']))
        try:checker.validate(result, inspect_only=inspect_only)
        finally:checker.record=None;checker.deleteLater()
        return result

    def pending_handoff(self, batch_id):
        from .codex_image_handoff import receipt_identity
        batch = self.jobs.batch(batch_id)
        root = self.jobs.directory(batch_id)
        for record in self.jobs.unreceived_image_rounds(batch_id):
            directory = root/'rounds'/f"{record['ordinal']:04d}-image"
            receipt = directory/'image-receipt.json'
            try:
                if receipt.is_file():
                    value = json.loads(receipt.read_text(encoding='utf-8'))
                    receipt_identity(self.jobs, record, value)
                    attempt = value['attempt']
                    result = value['result']
                    if not {'attempt','output','sha256','width','height','format','status'} <= attempt.keys():
                        continue
                    if not isinstance(result, dict) or not {'saved_image','image_sha256','round_id'} <= result.keys():
                        continue
                else:
                    self.legacy_image_result(record, batch, root, directory, inspect_only=True)
                return record
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        return None

    def auto_recover_pending(self, batch_id):
        result = dict(recovered=0, pending=None, reason='', busy=False)
        while record := self.pending_handoff(batch_id):
            if self.running or self.jobs.session_running(self.jobs.batch(batch_id)):
                result.update(busy=True)
                break
            try:
                self.recover_handoff(record['id'])
            except CodexResubmitRequired:
                result.update(pending=record, reason='笔记内容已变化，请核对旧图。')
                break
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, StopIteration):
                result.update(pending=record, reason='图片文件或笔记已变化，请检查后重试。')
                break
            result['recovered'] += 1
        return result

    def ignore_handoff(self, identity):
        record = self.jobs.round(identity)
        batch = self.jobs.batch(record['batch_id'])
        lock = QLockFile(str(self.jobs.directory(batch['id'])/'execution.lock'))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise ValueError('任务仍在运行，请稍后重试。')
        try:
            def ignore(c):
                c.execute('BEGIN IMMEDIATE')
                if self.jobs._session_running(c, batch):
                    raise ValueError('请等待当前请求结束。')
                c.execute('INSERT OR IGNORE INTO app_meta(key,value) VALUES (?,?)',
                          ('codex_ignored_image:'+identity, '1'))
            self.jobs.db.submit(ignore).result()
        finally:
            lock.unlock()

    def recover_handoff(self,identity):
        """Register a locally verified candidate without launching a process."""
        if self.running:raise ValueError('请等待当前请求结束后再恢复交接。')
        record=self.jobs.round(identity);batch=self.jobs.batch(record['batch_id']);root=self.jobs.directory(batch['id'])
        if self.jobs.session_running(batch):raise ValueError('请先等待本会话的当前请求结束。')
        self.jobs.compatible(batch)
        lock=QLockFile(str(root/'execution.lock'));lock.setStaleLockTime(0)
        if not lock.tryLock(0):raise ValueError('任务仍被执行者占用，不能恢复交接。')
        directory=root/'rounds'/f"{record['ordinal']:04d}-image"
        try:
            if record['kind']!='image' or record['state'] in ('queued','running'):raise ValueError('请选择已结束的图片轮次。')
            if self.jobs.db.get('codex_ignored_image:'+identity, ''):
                raise ValueError('这张旧图已经忽略。')
            existing = self.jobs.library.query('SELECT id FROM codex_image_candidates WHERE round_id=?', (identity,))
            if existing:
                return existing[0]['id']
            from .codex_image_handoff import resume_receipt
            if (directory/'image-receipt.json').is_file():result=resume_receipt(self.jobs,record)
            else:
                result=self.legacy_image_result(record,batch,root,directory)
            return self.jobs.recover_handoff(identity,result)
        finally:lock.unlock()
