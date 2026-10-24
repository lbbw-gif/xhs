"""Host adapter: local mapping and diagnostic events, never webpage operations."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import logging
from .publication_contracts import CORE_VERSION, CoreResult, PublishJob
from .publication_settings import load_config, validate_options
from .publication_state import FillError
from .topics import parse_topics


def validate_account(account):
    if (account.get('base_url') != 'http://127.0.0.1:54345'
            or not account.get('profile_id')
            or type(account.get('sequence')) is not int or account['sequence'] <= 0):
        raise FillError('请明确选择并核对本地比特窗口。')


def task_fields(snapshot, paths):
    validate_account(snapshot['account'])
    if not paths or len(paths) != len(snapshot['images']):
        raise FillError('图片清单不完整。')
    options = validate_options(snapshot.get('publication_options', {'bind_product': True}))
    from . import manual_notes
    if manual_notes.is_manual_snapshot(snapshot):
        if not manual_notes.ENABLED:
            raise FillError('历史无商品资料必须使用手动笔记版兼容入口。')
        options = {'bind_product': False}
    elif manual_notes.ENABLED:
        raise FillError('手动笔记版兼容入口不接受商品资料。')
    product_id = snapshot['product']['external_id'] if options['bind_product'] else None
    if options['bind_product'] and (not isinstance(product_id, str) or not product_id.strip()):
        raise FillError('已勾选绑定商品，请填写有效商品 ID，或取消绑定商品后重新预览计划。')
    copy = snapshot['copy']
    digest = hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    return PublishJob(digest, snapshot['account']['sequence'], snapshot['account']['profile_id'],
                      tuple(paths), tuple(i['sha256'] for i in snapshot['images']),
                      copy['title'], copy['body'], tuple(parse_topics(copy['topics'])),
                      options['bind_product'], product_id)


def bind_window(sequence):
    if type(sequence) is not int or sequence <= 0:
        raise FillError('无效窗口编号。')
    from .caopanshou_core.entry import bind_window as core_bind
    return core_bind(sequence)


class CaopanshouPublisher:
    def __init__(self, account, root, *, offline_core=None, offline_core_factory=None, fill_test_scope=None,
                 window_action=None, window_layouts=None):
        validate_account(account)
        if account.get('simulation') and offline_core is None and offline_core_factory is None:
            raise FillError('模拟账号不能交给真实操盘手执行器。')
        self.expected_account = deepcopy(account)
        self.root = Path(root)
        if offline_core is not None and offline_core.simulated is not True:
            raise FillError('离线核心必须明确标记为模拟。')
        self.offline_core = offline_core
        self.offline_core_factory = offline_core_factory
        self.fill_test_scope = fill_test_scope
        config = load_config(root) if window_action is None or window_layouts is None else None
        self.window_action = config['after_publish_window'] if window_action is None else window_action
        if self.window_action not in ('keep', 'minimize'):
            raise FillError('发布完成后窗口设置无效。')
        from .caopanshou_core.desktop_layout import WindowLayoutPlan
        self.window_layouts = window_layouts if window_layouts is not None else WindowLayoutPlan(
            [account['sequence']], config['browser_layout'])
        if not isinstance(self.window_layouts, WindowLayoutPlan) or account['sequence'] not in self.window_layouts.sequences:
            raise FillError('窗口不属于本批排列范围。')
        self.window_completion = True

    def set_window_completion(self, enabled):
        self.window_completion = bool(enabled)

    def execute(self, fields, stop, notify, identity, *, fill_only=False):
        from .caopanshou_core import entry, EvidenceMissing
        from .operation_log import safe_text
        if not isinstance(fields, PublishJob):
            raise FillError('无效操盘手任务契约。')
        if (fields.sequence, fields.profile_id) != (self.expected_account['sequence'], self.expected_account['profile_id']):
            raise FillError('任务窗口与执行器不一致。')
        if self.fill_test_scope is not None:
            self.fill_test_scope.validate(fields,fill_only)
        if not identity or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in identity):
            raise FillError('执行标识无效。')
        folder = self.root / 'logs' / 'caopanshou' / identity
        folder.mkdir(parents=True, exist_ok=False)
        logger = logging.Logger('caopanshou.' + identity, logging.INFO)
        handler = logging.FileHandler(folder / 'execution.log', encoding='utf-8')
        logger.addHandler(handler)
        result = CoreResult({}, logs=str(folder / 'execution.log'),
                            config={'bind_product': fields.bind_product,
                                    'after_publish_window': self.window_action,
                                    'browser_layout': self.window_layouts.mode})
        if self.offline_core is not None or self.offline_core_factory is not None:
            result.config['simulation'] = True
        def event(stage):
            result.stage = stage
            if stage == 'success_page':
                result.success_page = True
            if stage == 'post_publish_warning':
                result.post_warning = True
            logger.info('[操盘手核心事件] %s', stage)
            notify(stage)
            if stage == 'submit_intent':
                result.attempted = True
        try:
            logger.info('[接口适配] mode=%s bind_product=%s', 'fill_only' if fill_only else 'publish', fields.bind_product)
            if stop.is_set():
                result.raw = {'status': 'cancelled', 'error_type': 'cancelled'}
            else:
                offline_core = self.offline_core_factory(fields,folder) if self.offline_core_factory is not None else self.offline_core
                if offline_core is None:
                    result.raw = entry.execute(fields, stop, event, identity, fill_only=fill_only, logger=logger,
                                              folder=folder,fill_test_scope=self.fill_test_scope,
                                              window_layouts=self.window_layouts,
                                              window_action=self.window_action if self.window_completion and not fill_only else 'keep')
                else:
                    result.raw = entry.execute_offline(offline_core, fields, stop, event,
                                                       identity, fill_only=fill_only)
                # Core flags remain authoritative even if an event receiver
                # throws after page success or after persisting submit intent.
                result.attempted |= bool(result.raw.get('attempted'))
                result.success_page |= bool(result.raw.get('success_page'))
                result.post_warning |= result.raw.get('error_type') == 'post_publish'
                result.post_warning |= bool(result.raw.get('cleanup_warnings'))
                result.screenshots = next(iter(result.raw.get('screenshots', [])), '')
        except EvidenceMissing as exc:
            result.raw = {'status': 'failed', 'error_type': 'evidence_missing', 'error': str(exc)}
            logger.info('[证据阻塞] %s', exc)
        except Exception as exc:
            result.raw = {'status': 'failed', 'error_type': 'unknown', 'error': safe_text(str(exc))}
            logger.error('[执行异常] %s', safe_text(str(exc)))
        finally:
            handler.close()
            logger.removeHandler(handler)
        return result

    def close(self):
        pass


class CaopanshouBatch:
    def __init__(self, accounts, root, *, offline_core_factory=None, layout_sequences=None):
        self.accounts = deepcopy(accounts)
        self.root = Path(root)
        self.publishers = {}
        self.offline_core_factory = offline_core_factory
        config = load_config(root)
        self.window_action = config['after_publish_window']
        from .caopanshou_core.desktop_layout import WindowLayoutPlan
        self.window_layouts = WindowLayoutPlan(self.accounts if layout_sequences is None else layout_sequences,
                                               config['browser_layout'])
        if not set(self.accounts) <= set(self.window_layouts.sequences):
            raise FillError('执行窗口不在本批排列范围内。')
        profiles = set()
        for seq, account in self.accounts.items():
            validate_account(account)
            if seq != account['sequence'] or account['profile_id'] in profiles:
                raise FillError('批次窗口编号或环境重复。')
            profiles.add(account['profile_id'])

    def publisher(self, account):
        seq = account['sequence']
        if self.accounts.get(seq) != account:
            raise FillError('窗口不属于当前执行批次。')
        if seq not in self.publishers:
            self.publishers[seq] = CaopanshouPublisher(account, self.root,offline_core_factory=self.offline_core_factory,
                                                     window_action=self.window_action,window_layouts=self.window_layouts)
        return self.publishers[seq]

    def close(self):
        for publisher in self.publishers.values():
            publisher.close()
        self.publishers.clear()
