"""Three bounded Codex rounds; intentionally independent from the production app."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from uuid import UUID

from PIL import Image
from PySide6.QtCore import QObject, QProcess, QTimer, Signal


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def result_schema():
    fields = {k: {'type': 'string'} for k in (
        'batch_id', 'stage', 'request_sha256', 'title', 'body', 'topics', 'feedback_applied')}
    fields.update(round_no={'type': 'integer'}, visual_observations={'type': 'array', 'items': {'type': 'string'}},
                  image_status={'type': 'string', 'enum': ['not_requested', 'generated', 'unavailable', 'failed']})
    for key in ('image_path', 'image_tool', 'image_error'):
        fields[key] = {'type': ['string', 'null']}
    return {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}


def command(settings, package, round_dir, session, image_paths, image):
    args = [settings['codex'], '--no-daemon', '-a', 'never', '-s', 'workspace-write', '-C', str(package), 'exec']
    if session:
        UUID(session)
        args += ['resume']
    args += ['--ignore-user-config', '--skip-git-repo-check', '--json',
             '--enable' if image else '--disable', 'image_generation']
    for feature in ('plugins', 'memories', 'multi_agent', 'computer_use', 'browser_use',
                    'shell_tool', 'unified_exec', 'apps', 'unbounded_connection_retries'):
        args += ['--disable', feature]
    args += ['-c', 'model_provider="openai"', '-c', 'model_reasoning_effort=' + json.dumps(settings['effort']),
             '-c', 'web_search="disabled"', '-c', 'project_doc_max_bytes=0',
             '--model', settings['model'], '--output-schema', str(round_dir / 'schema.json'),
             '-o', str(round_dir / 'result.json')]
    for path in image_paths:
        args += ['--image', str(path)]
    if session:
        args.append(session)
    args.append('-')
    return args


class Controller(QObject):
    changed = Signal()
    completed = Signal(object)

    def __init__(self, package, parent=None, command_override=None):
        super().__init__(parent)
        self.root = Path(package).resolve()
        self.sample = read(self.root / 'sample.json')
        self.settings = read(self.root / 'settings.json')
        self.state_path = self.root / 'state.json'
        self.state = read(self.state_path) if self.state_path.exists() else dict(
            status='ready', session_id=None, rounds=[], candidate=None, image=None, confirmed_copy=None)
        self.override = command_override
        self.process = None
        self.buffer = b''
        self.reason = None
        self.stderr_file = self.events_file = None
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        if self.state['status'] == 'running':
            self.state['status'] = 'interrupted'
            self.state['error'] = '上次运行中断；本 Demo 不自动恢复或重试。'
            self.save()

    def save(self):
        write(self.state_path, self.state)
        self.changed.emit()

    def check_inputs(self):
        for item in self.sample['images']:
            path = (self.root / item['path']).resolve()
            if not path.is_relative_to(self.root) or sha(path) != item['sha256']:
                raise ValueError('隔离输入素材已变化，停止请求。')

    def build_request(self, stage, feedback, candidate):
        if stage == 'copy':
            feedback = ''
        payload = dict(batch_id=self.sample['batch_id'], round_no=len(self.state['rounds']) + 1,
                       stage=stage, source_slot_id=self.sample['source_slot_id'],
                       product=self.sample['product'], original=self.sample['original'],
                       current_candidate=candidate, feedback=feedback,
                       images=[{k: item[k] for k in ('role', 'path', 'sha256')} for item in self.sample['images']])
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode('utf-8')
        payload['request_sha256'] = hashlib.sha256(raw).hexdigest()
        return payload

    def prompt(self, payload):
        policy = '''这是用户授权的独立软件联调，仅使用下面给出的商品、文案和三张附图，不读取其他文件、配置、账号或凭据。
不使用 shell、浏览器、连接器、子代理、外部 API、其他图片服务，不请求用户输入。严格以指定 JSON Schema 返回结果。
附图顺序：第一、二张为目标商品主图；第三张为待修改的原始目标图。请实际观察附图，在 visual_observations 中分别简述三张图，不能只复述文件名。
商品材质、功效、价格等未知信息不能凭图补造。标题20字以内，正文与话题围绕目标商品。
结果的 batch_id、round_no、stage、request_sha256 必须逐字对应输入。当前是软件控制的一轮任务，完成后立即返回，不等待下一步、不自行继续其他阶段。
'''
        if payload['stage'] == 'image':
            policy += '''软件已经确认 current_candidate，它是图片阶段的文案定稿，原样返回 title/body/topics。
仅调用原生 image_gen/image_generation 工具一次，编辑第三张目标原图：用前两张商品图所示耳饰替换原图耳饰。
以目标原图为编辑基础，保留人物、姿态、服装、背景、构图和光照；只改耳饰及必要的局部衔接。不要另造一张无关商品图。
必须把目标原图与商品主图作为编辑参考，以下路径都是允许读取的隔离副本：
'''
            policy += '\n'.join(item['role'] + ': ' + str(self.root / item['path']) for item in self.sample['images'])
            policy += '''
生成成功，image_status=generated，image_tool 填实际工具名，image_path 填工具真实返回的本地绝对路径。
没有原生工具则 unavailable；调用失败则 failed。没有真实路径则填null并说明，不编造路径，不重试、不第二次调用、不用绘图代码代替。
feedback_applied说明本轮使用了已确认文案。'''
        else:
            policy += '''本轮只改写文案，绝不生成或编辑图片；image_status=not_requested，image_path/image_tool/image_error=null。
首轮参考 original 改写；第二轮必须以 current_candidate 为基础落实 feedback，并在 feedback_applied 中说明修改。
请结合商品主图识别外观、结构与佩戴特点，尽量保留原文语气和合适话题。'''
        return policy + '\n输入 JSON：\n' + json.dumps(payload, ensure_ascii=False, indent=2)

    def start(self, stage, feedback='', candidate=None):
        if os.environ.get('XHS_OFFLINE_SERVICES') == '1' and not self.override:
            raise ValueError('普通离线回归禁止启动真实 Codex。')
        expected = {'copy': 'ready', 'rewrite': 'copy_done', 'image': 'rewrite_done'}
        if stage not in expected or self.state['status'] != expected[stage] or self.process:
            raise ValueError('当前阶段不能启动，Demo 不重试、不重复执行。')
        if len(self.state['rounds']) >= 3:
            raise ValueError('已达到本次三轮授权上限。')
        if stage == 'rewrite' and not feedback.strip():
            raise ValueError('请填写修改意见。')
        if stage != 'copy' and not all(isinstance(candidate.get(f), str) and candidate[f].strip() for f in ('title', 'body', 'topics')):
            raise ValueError('候选文案不完整。')
        self.check_inputs()
        payload = self.build_request(stage, feedback, candidate)
        self.round_dir = self.root / 'rounds' / ('%02d-%s' % (payload['round_no'], stage))
        self.round_dir.mkdir(parents=True, exist_ok=False)
        write(self.round_dir / 'request.json', payload)
        write(self.round_dir / 'schema.json', result_schema())
        self.prompt_bytes = self.prompt(payload).encode('utf-8')
        (self.round_dir / 'prompt.txt').write_bytes(self.prompt_bytes)
        if stage == 'image':
            self.state['confirmed_copy'] = candidate
        self.active = dict(stage=stage, round_no=payload['round_no'], request_sha256=payload['request_sha256'],
                           session_before=self.state['session_id'], started_epoch=time.time(),
                           image_enabled=stage == 'image', attached_images=payload['images'], state='running')
        self.state['rounds'].append(self.active)
        self.state['status'] = 'running'
        self.reason = None
        self.buffer = b''
        self.observed_sessions = []
        self.started_clock = time.monotonic()
        self.limit = self.settings['image_timeout' if stage == 'image' else 'copy_timeout']
        args = command(self.settings, self.root, self.round_dir, self.state['session_id'],
                       [self.root / item['path'] for item in self.sample['images']], stage == 'image')
        if self.override:
            args = self.override(args, self.round_dir, payload, self.state['session_id'])
        write(self.round_dir / 'launch.json', dict(args=args, auth='existing ChatGPT login', no_retry=True))
        self.save()
        self.events_file = (self.round_dir / 'events.jsonl').open('ab', buffering=0)
        self.stderr_file = (self.round_dir / 'stderr.txt').open('ab', buffering=0)
        from PySide6.QtCore import QProcessEnvironment
        environment = QProcessEnvironment.systemEnvironment()
        for name in ('OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_ORGANIZATION', 'OPENAI_PROJECT', 'CODEX_THREAD_ID'):
            environment.remove(name)
        environment.insert('PYTHONUTF8', '1')
        self.process = QProcess(self)
        self.process.setProcessEnvironment(environment)
        self.process.setWorkingDirectory(str(self.root))
        self.process.started.connect(self.on_started)
        self.process.readyReadStandardOutput.connect(self.read_stdout)
        self.process.readyReadStandardError.connect(self.read_stderr)
        self.process.finished.connect(self.finish)
        self.process.errorOccurred.connect(self.process_error)
        self.timer.start()
        self.process.start(args[0], args[1:])

    def on_started(self):
        self.active['pid'] = self.process.processId()
        self.save()
        self.process.write(self.prompt_bytes)
        self.process.closeWriteChannel()

    def read_stdout(self):
        data = bytes(self.process.readAllStandardOutput())
        self.events_file.write(data)
        self.buffer += data
        while b'\n' in self.buffer:
            line, self.buffer = self.buffer.split(b'\n', 1)
            try:
                event = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                continue
            if event.get('type') == 'thread.started':
                session = event.get('thread_id')
                try:
                    UUID(session)
                except (ValueError, TypeError, AttributeError):
                    self.stop('invalid_session')
                    return
                self.observed_sessions.append(session)
                expected = self.state['session_id']
                if expected and expected != session:
                    self.stop('session_mismatch')
                    return
                self.state['session_id'] = session
                self.save()
            if event.get('type') in ('turn.failed', 'error'):
                self.active['event_error'] = event

    def read_stderr(self):
        self.stderr_file.write(bytes(self.process.readAllStandardError()))

    def process_error(self, error):
        if error == QProcess.FailedToStart:
            self.reason = 'failed_to_start'
            self.finish(-1, QProcess.CrashExit)

    def tick(self):
        if time.monotonic() - self.started_clock >= self.limit:
            self.stop('timeout')
        else:
            self.changed.emit()

    def stop(self, reason='stopped'):
        if not self.process or self.reason:
            return
        self.reason = reason
        pid = self.process.processId()
        if pid and os.name == 'nt':
            try:
                subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True,
                               timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self.process and self.process.state() != QProcess.NotRunning:
            self.process.kill()

    def validate(self, result):
        for field in ('batch_id', 'round_no', 'stage', 'request_sha256'):
            expected = self.sample['batch_id'] if field == 'batch_id' else self.active[field]
            if result.get(field) != expected:
                raise ValueError('返回身份不匹配：' + field)
        if not self.observed_sessions or len(set(self.observed_sessions)) != 1:
            raise ValueError('缺少可核验的本轮会话事件。')
        self.check_inputs()
        if any(not isinstance(result.get(f), str) or not result[f].strip() for f in ('title', 'body', 'topics')):
            raise ValueError('返回文案不完整。')
        if len(result.get('visual_observations', [])) != 3:
            raise ValueError('缺少三张输入图的观察结果。')
        if self.active['stage'] != 'image':
            if result.get('image_status') != 'not_requested' or result.get('image_path') is not None or result.get('image_tool') is not None:
                raise ValueError('文案阶段返回了未授权的图片结果。')
            generated = Path.home() / '.codex/generated_images' / self.state['session_id']
            if generated.exists() and any(generated.iterdir()):
                raise ValueError('文案审核前出现了图片文件。')
            if self.active['stage'] == 'rewrite':
                previous = read(self.round_dir / 'request.json')['current_candidate']
                if all(previous[f] == result[f] for f in ('title', 'body', 'topics')):
                    raise ValueError('反馈轮没有修改文案。')
            self.state['candidate'] = {f: result[f] for f in ('title', 'body', 'topics')}
            self.state.pop('candidate_draft', None)
        else:
            if {f: result[f] for f in ('title', 'body', 'topics')} != self.state['confirmed_copy']:
                raise ValueError('图片阶段改动了已确认文案。')
            if result.get('image_status') != 'generated' or not result.get('image_tool'):
                raise ValueError('没有生成原生图片：' + str(result.get('image_error')))
            image_path = result.get('image_path')
            if not isinstance(image_path, str) or not Path(image_path).is_absolute():
                raise ValueError('图片工具未返回绝对路径。')
            source = Path(image_path).resolve()
            allowed = (Path.home() / '.codex/generated_images' / self.state['session_id']).resolve()
            if not source.is_relative_to(allowed) or not source.is_file():
                raise ValueError('图片不属于本次会话，拒绝猜测其他目录的结果。')
            files = [p for p in allowed.rglob('*') if p.is_file()]
            if len(files) != 1 or source.stat().st_mtime < self.active['started_epoch'] - 2:
                raise ValueError('生成图片数量或时间不符合本次一次出图范围。')
            with Image.open(source) as image:
                info = dict(format=image.format, width=image.width, height=image.height)
                image.verify()
            output = self.root / 'output'
            output.mkdir(exist_ok=True)
            target = output / ('candidate' + source.suffix.lower())
            shutil.copyfile(source, target)
            if sha(source) != sha(target):
                raise ValueError('图片副本哈希不一致。')
            self.state['image'] = dict(path=str(target), source=str(source), sha256=sha(target), **info)

    def finish(self, exit_code, exit_status):
        if self.process is None:
            return
        self.timer.stop()
        self.read_stdout()
        self.read_stderr()
        self.events_file.close()
        self.stderr_file.close()
        process = self.process
        self.process = None
        process.deleteLater()
        self.active.update(exit_code=exit_code, elapsed_seconds=round(time.monotonic() - self.started_clock, 3),
                           session_id=self.state['session_id'])
        try:
            if self.reason:
                raise ValueError(self.reason)
            if exit_code != 0 or self.active.get('event_error'):
                raise ValueError('Codex 异常退出，请查看本轮日志。')
            result = read(self.round_dir / 'result.json')
            self.validate(result)
            self.active['state'] = 'succeeded'
            self.state['status'] = {'copy': 'copy_done', 'rewrite': 'rewrite_done', 'image': 'complete'}[self.active['stage']]
            self.state.pop('error', None)
        except Exception as error:
            self.active['state'] = self.reason or 'failed'
            self.active['error'] = str(error)
            self.state.update(status=self.active['state'], error=str(error))
        write(self.round_dir / 'process.json', self.active)
        self.save()
        self.completed.emit(dict(self.active))
