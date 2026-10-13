"""Host adapter for the VL single-note lifecycle. Never uses legacy webpage code."""
from copy import deepcopy
from dataclasses import dataclass, asdict, field
from pathlib import Path
import json
import logging
import unicodedata
from .publication_state import FillError
from .topics import parse_topics
from .title_policy import count_title

CORE_VERSION = 'VL.6.5.6-reconstructed+host.1'
TYPING_SPEEDS = ('150-180','180-210','200-240','240-280','280-320')
DEFAULT_CONFIG = dict(typing_speed='200-240', after_action='最小化')


def load_config(root):
    path = Path(root) / 'vl-publish-settings.json'
    value = {**DEFAULT_CONFIG, **(json.loads(path.read_text('utf-8')) if path.exists() else {})}
    if value['typing_speed'] not in TYPING_SPEEDS or value['after_action'] not in ('最小化','保持'):
        raise FillError('VL 发布设置无效，请重新保存。')
    return value


def validate_account(account):
    if (account.get('base_url') != 'http://127.0.0.1:54345' or not account.get('profile_id')
            or type(account.get('sequence')) is not int or account['sequence'] <= 0):
        raise FillError('请明确选择并核对本地比特窗口。')


def task_fields(snapshot, paths):
    copy = snapshot['copy']
    topics = parse_topics(copy['topics'])
    if not paths or len(paths) != len(snapshot['images']):
        raise FillError('图片清单不完整。')
    if any(',' in p or p != p.strip() for p in paths):
        raise FillError('图片路径包含逗号或首尾空格，VL 素材格式无法无损表达；未连接浏览器。')
    if not copy['title'].strip() or not copy['body'].strip() or count_title(copy['title']) > 20:
        raise FillError('请填写完整文案，标题不能超过 20 字；不会自动截断。')
    if len(paths)>18 or any(image.get('size',0)>32*1024*1024 for image in snapshot['images']):
        raise FillError('图片不能超过 18 张，单张不能超过 32MB。')
    if len(topics)>10 or len(copy['body'])+sum(len(t)+2 for t in topics)>1000:
        raise FillError('正文与话题合计过长，或话题超过 10 个；不会自动截断。')
    if any(unicodedata.category(c)=='Cc' and c not in '\r\n' for value in (copy['title'],copy['body'],*topics) for c in value):
        raise FillError('文案含不支持的控制字符，请先修改。')
    product = snapshot['product']['external_id']
    from . import manual_notes
    if manual_notes.is_manual_snapshot(snapshot):
        if not manual_notes.ENABLED:
            raise FillError('无商品笔记必须使用手动笔记版发布。')
        product = ''
    elif manual_notes.ENABLED:
        raise FillError('手动笔记版不接受商品笔记。')
    elif not product or product != product.strip() or '>>>' in product or ',' in product:
        raise FillError('商品 ID 无法无损转换为 VL 商品字段。')
    # Cover is already the first image in the host order. VL combines cover + images.
    return {'发布平台':'小红书', '窗口序号':str(snapshot['account']['sequence']),
            '执行类型':'立即执行', '笔记类型':'图文', '封面':'', '图片视频素材':','.join(paths),
            '标题':copy['title'], '正文':copy['body'], '话题':','.join(topics), '商品':product,
            '@用户':'', '群聊':'', '原创声明':'', '自主声明':'', '自主拍摄地点':'',
            '自主拍摄时间':'', '地点':'', '发布时间':'', '发布后等待时间':0}


@dataclass
class CoreResult:
    raw: dict
    attempted: bool = False
    success_page: bool = False
    post_warning: bool = False
    stage: str = ''
    logs: str = ''
    screenshots: str = ''
    config: dict = field(default_factory=dict)

    def evidence(self):
        return {'core_version':CORE_VERSION, **asdict(self)}


def bind_window(sequence):
    """Explicit UI action only; does not attach to or inspect a webpage."""
    if type(sequence) is not int or sequence <= 0:
        raise FillError('无效窗口编号。')
    from .vl_core.rpa_bitbrowser_api import find_window_by_seq
    info = find_window_by_seq(logging.getLogger('vl.bind'), sequence, 54345)
    if not info:
        raise FillError('未找到指定窗口。')
    return dict(base_url='http://127.0.0.1:54345', profile_id=info['id'], sequence=sequence,
                identity_mode='window', account_id='', account_name='', simulation=False)


class VLPublisher:
    def __init__(self, account, root, *, config=None):
        validate_account(account)
        if account.get('simulation'):
            raise FillError('模拟账号不能交给真实 VL 执行器。')
        self.expected_account = deepcopy(account)
        self.root = Path(root)
        self.config = dict(config or load_config(root))
        self.ws_url = None

    def execute(self, fields, stop, notify, identity, *, fill_only=False):
        if fields.get('笔记类型')!='图文' or fields.get('执行类型')!='立即执行' or fields.get('发布平台')!='小红书':
            raise FillError('首版仅支持小红书图文立即发布。')
        from .vl_core.rpa_bitbrowser_api import find_window_by_seq
        from .vl_core.rpa_multithreading_run import launch_or_reuse_window_cancellable, get_default_browser_args
        from .vl_core.rpa_publish_orchestrator import run_publish_rpa_on_window
        from .vl_core.rpa_manager_screenshot import ScreenshotManager
        from .vl_core.rpa_error_utils import classify_rpa_error
        directory = self.root / 'logs/vl' / identity
        directory.mkdir(parents=True, exist_ok=False)
        logger = logging.Logger('vl.' + identity, level=logging.DEBUG)
        handler = logging.FileHandler(directory/'execution.log', encoding='utf-8')
        logger.addHandler(handler)
        screen_dir = directory/'screenshots'
        screen_dir.mkdir()
        screenshots = ScreenshotManager(enabled=True, base_dir=str(screen_dir), sys_logger=logger)
        outcome = CoreResult({}, logs=str(directory/'execution.log'), screenshots=str(screen_dir),config=deepcopy(self.config))
        def event(stage):
            outcome.stage = stage
            # Success evidence is remembered before any fallible local write.
            if stage == 'success_page':outcome.success_page = True
            if stage == 'post_publish_warning':outcome.post_warning = True
            notify(stage)
            if stage == 'submit_intent':outcome.attempted = True
        account = self.expected_account
        try:
            event('准备窗口')
            if stop.is_set():
                return CoreResult({'status':'cancelled','error_type':'cancelled'})
            seq = account['sequence']
            args = get_default_browser_args()
            if not self.ws_url:
                info = find_window_by_seq(logger, seq, 54345)
                if not info or info['id'] != account['profile_id']:
                    outcome.raw = {'status':'failed','error_type':'window_error','error':'窗口环境已变化'}
                    return outcome
                self.ws_url = launch_or_reuse_window_cancellable(logger, seq, 54345,
                    browser_args=args, stop_check=stop.is_set, window_info=info)
            task = deepcopy(fields)
            task['_host_notify'] = event
            task['_fill_only'] = fill_only
            outcome.raw = run_publish_rpa_on_window(seq, self.ws_url, 1, 1, 54345,
                self.config['typing_speed'], None if fill_only or self.config['after_action']=='保持' else self.config['after_action'],
                account['profile_id'], task_config=task, screenshot_mgr=screenshots, sys_logger=logger,
                browser_args=args, stop_check=stop.is_set, allowed_platforms=['xhs'])
            return outcome
        except Exception as exc:
            outcome.raw = {'status':'failed', 'error_type':classify_rpa_error(exc), 'error':str(exc)}
            return outcome
        finally:
            screenshots.shutdown()
            handler.close()
            logger.removeHandler(handler)

    def close(self):
        # VL run_rpa_on_window owns/joins its per-attempt monitor. The original
        # keeps the browser alive; do not add batch-end browser disconnects.
        self.ws_url = None


class VLBatch:
    """Freeze the explicitly selected windows and effective settings without I/O to BitBrowser."""
    def __init__(self, accounts, root):
        self.accounts = {seq:deepcopy(account) for seq,account in accounts.items()}
        self.root = Path(root)
        self.config = load_config(root)
        self.publishers = {}
        profiles = set()
        for seq,account in self.accounts.items():
            validate_account(account)
            if seq!=account['sequence'] or account['profile_id'] in profiles:
                raise FillError('批次窗口编号或环境重复。')
            profiles.add(account['profile_id'])

    def publisher(self, account):
        seq = account['sequence']
        if self.accounts.get(seq)!=account:raise FillError('窗口不属于当前执行批次。')
        if seq not in self.publishers:
            self.publishers[seq]=VLPublisher(account,self.root,config=self.config)
        return self.publishers[seq]

    def close(self):
        for publisher in self.publishers.values():publisher.close()
        self.publishers.clear()
