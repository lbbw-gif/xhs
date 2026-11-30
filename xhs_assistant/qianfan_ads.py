"""Qianfan / Chengfeng standard ad packages, plan splitting, and execution batches."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re
from uuid import uuid4

from .library import encode, now, rows
from .qianfan import BEIJING, NOTE_ID

AD_MODE_STANDARD = 'standard'
AD_MODE_R2 = 'r2'
AD_MODES = (AD_MODE_STANDARD, AD_MODE_R2)
FIXED_MARKETING_GOAL = '商品推广'
FIXED_MARKETING_SCENE = '日常销售'
FIXED_AD_TYPE = '通投广告'
MARKETING_GOALS = (FIXED_MARKETING_GOAL,)
MARKETING_SCENES = (FIXED_MARKETING_SCENE,)
AD_TYPES_BY_SCENE = {
    FIXED_MARKETING_SCENE: (FIXED_AD_TYPE,),
}
R2_DELIVERY_MODE = '全域推广'
DELIVERY_MODES = ('托管plus', '托管', R2_DELIVERY_MODE)
MAX_PRODUCTS_BY_MODE = {
    '托管plus': 1,
    '托管': 18,
    R2_DELIVERY_MODE: 1,
}
DAILY_SALE_GOALS = (
    '7日总支付ROI',
    '7日总支付订单量',
    '1日总支付ROI',
    '1日总支付订单量',
    '7日总下单ROI',
    '7日总下单订单量',
    '商品访客量',
)
PROMOTE_GOALS_BY_SCENE_AND_AD_TYPE = {
    (FIXED_MARKETING_SCENE, FIXED_AD_TYPE): DAILY_SALE_GOALS,
}
BIDDING_WAYS_BY_SCENE = {
    FIXED_MARKETING_SCENE: ('控成本投放', '放量投放'),
}
DELIVERY_TIME_MODES = ('从今天起长期投放', '设置开始与结束日期')
BUDGET_MODES = ('不限', '自定义预算')
DELIVERY_SPEEDS = ('加速投放', '匀速投放')
CROWD_MODES = ('智能定向',)
GENDERS = ('不限', '男', '女')
AGE_MODES = ('不限', '自定义')
AGE_GROUPS = ('18-22', '23-27', '28-32', '>32')
EXPANSION_MODES = ('不开启', '开启')

MAX_PLAN_NAME_LEN = 50
MAX_NOTES_BATCH = 100
R2_MAX_NOTES_BATCH = 200
R2_MAX_PLANS_PER_PRODUCT = 1
PLUS_MAX_PLANS_PER_PRODUCT = 5
PLUS_STRATEGY_SPLIT = 'split_multi_plan'
PLUS_STRATEGY_SINGLE = 'single_plan_all'
PLUS_STRATEGIES = (PLUS_STRATEGY_SPLIT, PLUS_STRATEGY_SINGLE)
MANAGED_MAX_PRODUCTS = MAX_PRODUCTS_BY_MODE['托管']
MANAGED_STRATEGY_MULTI = 'managed_multi_product'
MANAGED_STRATEGY_SINGLE_ALL = 'managed_single_all'
MANAGED_STRATEGY_SINGLE_SPLIT = 'managed_single_split'
MANAGED_STRATEGIES = (
    MANAGED_STRATEGY_MULTI,
    MANAGED_STRATEGY_SINGLE_ALL,
    MANAGED_STRATEGY_SINGLE_SPLIT,
)
LOW_BID_THRESHOLD = Decimal('2.0')
FIXED_DELIVERY_TIME_MODE = '从今天起长期投放'

BATCH_STATES = ('ready', 'running', 'paused', 'completed', 'cancelled')
PLAN_STATES = ('queued', 'running', 'filled', 'published', 'failed', 'uncertain', 'cancelled')
EXECUTION_MODES = ('auto_publish', 'fill_only')
BATCH_ACTION_CREATE = 'create'
BATCH_ACTION_APPEND = 'append_notes'
BATCH_ACTION_SMART = 'smart'
BATCH_ACTIONS = (BATCH_ACTION_CREATE, BATCH_ACTION_APPEND)
SYNC_SCOPE_STANDARD = 'standard'
SYNC_SCOPE_R2 = 'r2'
SYNC_SCOPES = (SYNC_SCOPE_STANDARD, SYNC_SCOPE_R2)
AD_EDIT_URL_TEMPLATE = 'https://chengfeng.xiaohongshu.com/cf/ad/create/{campaign_id}?from=manage'
R2_AD_EDIT_URL_TEMPLATE = 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/{campaign_id}?from=manage'
REMOTE_PLAN_ID = re.compile(r'^\d{1,32}$')
REMOTE_PLANS_SYNCED_AT_KEY = 'qianfan_ad_remote_plans_synced_at'
R2_REMOTE_PLANS_SYNCED_AT_KEY = 'qianfan_ad_r2_remote_plans_synced_at'
NON_APPENDABLE_REMOTE_STATUSES = ('已删除', '已结束', '投放结束', '已归档')


def is_r2_mode(mode_or_config):
    if isinstance(mode_or_config, dict):
        if mode_or_config.get('ad_mode') == AD_MODE_R2:
            return True
        return normalize_remote_delivery_mode(mode_or_config.get('delivery_mode')) == R2_DELIVERY_MODE
    return normalize_remote_delivery_mode(mode_or_config) == R2_DELIVERY_MODE


def max_notes_for_mode(mode):
    return R2_MAX_NOTES_BATCH if is_r2_mode(mode) else MAX_NOTES_BATCH


def sanitize_ad_edit_url(edit_url, remote_plan_id, *, delivery_mode='托管plus'):
    rid = str(remote_plan_id or '').strip()
    raw = str(edit_url or '').strip()
    if is_r2_mode(delivery_mode):
        if rid and raw and re.fullmatch(
            rf'https://chengfeng\.xiaohongshu\.com/cf/ad/r2/create/{re.escape(rid)}(?:$|[/?#]).*',
            raw,
        ):
            return raw
        return R2_AD_EDIT_URL_TEMPLATE.format(campaign_id=rid)
    if rid and raw and re.fullmatch(
        rf'https://chengfeng\.xiaohongshu\.com/cf/ad/create/{re.escape(rid)}(?:$|[/?#]).*',
        raw,
    ):
        return raw
    return AD_EDIT_URL_TEMPLATE.format(campaign_id=rid)


def is_remote_plan_appendable(plan):
    status = str((plan or {}).get('status') or '').strip()
    return not any(token in status for token in NON_APPENDABLE_REMOTE_STATUSES)


def extract_missing_note_pairs(evidence):
    """Extract explicit (product_id, note_id) pairs reported as missing in ad job evidence."""
    missing = set()
    if not isinstance(evidence, dict):
        return missing
    for entry in evidence.get('notes') or ():
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get('product_id') or '').strip()
        if not NOTE_ID.fullmatch(pid):
            continue
        for raw_nid in entry.get('missing') or ():
            nid = str(raw_nid).strip()
            if NOTE_ID.fullmatch(nid):
                missing.add((pid, nid))
    return missing


def install_append_support(c):
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_ad_remote_plans (
        remote_plan_id TEXT PRIMARY KEY,
        plan_name TEXT NOT NULL,
        product_id TEXT NOT NULL DEFAULT '',
        product_name TEXT NOT NULL DEFAULT '',
        product_ids_json TEXT NOT NULL DEFAULT '[]',
        product_notes_json TEXT NOT NULL DEFAULT '{}',
        delivery_mode TEXT NOT NULL DEFAULT '托管plus',
        status TEXT NOT NULL DEFAULT '',
        note_ids_json TEXT NOT NULL DEFAULT '[]',
        note_count INTEGER NOT NULL DEFAULT 0,
        edit_url TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT '',
        raw_json TEXT NOT NULL DEFAULT '{}',
        synced_at TEXT NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS qianfan_ad_remote_plans_product ON qianfan_ad_remote_plans(product_id)')
    remote_cols = {row[1] for row in c.execute('PRAGMA table_info(qianfan_ad_remote_plans)')}
    if remote_cols and 'product_ids_json' not in remote_cols:
        c.execute("ALTER TABLE qianfan_ad_remote_plans ADD COLUMN product_ids_json TEXT NOT NULL DEFAULT '[]'")
        for rid, pid in c.execute(
            "SELECT remote_plan_id, product_id FROM qianfan_ad_remote_plans WHERE product_id != ''"
        ).fetchall():
            clean_pid = str(pid or '').strip()
            if NOTE_ID.fullmatch(clean_pid):
                c.execute(
                    'UPDATE qianfan_ad_remote_plans SET product_ids_json=? WHERE remote_plan_id=?',
                    (encode([clean_pid]), rid),
                )
    if remote_cols and 'product_notes_json' not in remote_cols:
        c.execute("ALTER TABLE qianfan_ad_remote_plans ADD COLUMN product_notes_json TEXT NOT NULL DEFAULT '{}'")
        for rid, pid, note_ids_json in c.execute(
            "SELECT remote_plan_id, product_id, note_ids_json FROM qianfan_ad_remote_plans WHERE product_id != ''"
        ).fetchall():
            clean_pid = str(pid or '').strip()
            if NOTE_ID.fullmatch(clean_pid):
                try:
                    nids = [
                        clean_n
                        for n in json.loads(note_ids_json or '[]')
                        if NOTE_ID.fullmatch(clean_n := str(n).strip())
                    ]
                except ValueError:
                    nids = []
                c.execute(
                    'UPDATE qianfan_ad_remote_plans SET product_notes_json=? WHERE remote_plan_id=?',
                    (encode({clean_pid: nids}), rid),
                )
    batch_cols = {row[1] for row in c.execute('PRAGMA table_info(qianfan_ad_batches)')}
    if batch_cols and 'action_type' not in batch_cols:
        c.execute("ALTER TABLE qianfan_ad_batches ADD COLUMN action_type TEXT NOT NULL DEFAULT 'create'")
    plan_cols = {row[1] for row in c.execute('PRAGMA table_info(qianfan_ad_plans)')}
    if plan_cols and 'remote_plan_id' not in plan_cols:
        c.execute("ALTER TABLE qianfan_ad_plans ADD COLUMN remote_plan_id TEXT NOT NULL DEFAULT ''")


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_ad_packages (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        ad_mode TEXT NOT NULL DEFAULT 'standard',
        config TEXT NOT NULL,
        created TEXT NOT NULL,
        updated TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_ad_batches (
        id TEXT PRIMARY KEY,
        package_id TEXT REFERENCES qianfan_ad_packages(id) ON DELETE SET NULL,
        package_name TEXT NOT NULL,
        package_snapshot TEXT NOT NULL,
        execution_mode TEXT NOT NULL CHECK(execution_mode IN ('auto_publish','fill_only')),
        state TEXT NOT NULL CHECK(state IN ('ready','running','paused','completed','cancelled')),
        created TEXT NOT NULL,
        updated TEXT NOT NULL,
        action_type TEXT NOT NULL DEFAULT 'create')''')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_ad_plans (
        id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL REFERENCES qianfan_ad_batches(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        plan_name TEXT NOT NULL,
        bid TEXT NOT NULL,
        items_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('queued','running','filled','published','failed','uncertain','cancelled')),
        message TEXT NOT NULL DEFAULT '',
        evidence TEXT NOT NULL DEFAULT '{}',
        created TEXT NOT NULL,
        updated TEXT NOT NULL,
        remote_plan_id TEXT NOT NULL DEFAULT '')''')
    c.execute('CREATE INDEX IF NOT EXISTS qianfan_ad_plans_batch ON qianfan_ad_plans(batch_id, position)')
    c.execute('''CREATE TABLE IF NOT EXISTS qianfan_ad_plan_notes (
        plan_id TEXT NOT NULL REFERENCES qianfan_ad_plans(id) ON DELETE CASCADE,
        product_id TEXT NOT NULL,
        note_id TEXT NOT NULL,
        PRIMARY KEY(plan_id, product_id, note_id))''')
    c.execute('CREATE INDEX IF NOT EXISTS qianfan_ad_plan_notes_note ON qianfan_ad_plan_notes(note_id)')
    install_append_support(c)


def default_standard_config():
    return {
        'ad_mode': 'standard',
        'marketing_goal': '商品推广',
        'marketing_scene': '日常销售',
        'ad_type': '通投广告',
        'delivery_mode': '托管plus',
        'promote_goal': '7日总支付ROI',
        'bidding_way': '控成本投放',
        'default_bid': '4.0',
        'fast_live': False,
        'fast_search': False,
        'fast_new_customer': True,
        'delivery_time_mode': '从今天起长期投放',
        'start_date': '',
        'end_date': '',
        'budget_mode': '自定义预算',
        'daily_budget': '300',
        'delivery_speed': '加速投放',
        'one_click_boost': False,
        'smart_notes': True,
        'pin_comment_component': False,
        'crowd_mode': '智能定向',
        'gender': '不限',
        'age_mode': '不限',
        'ages': [],
        'targeting_expansion': '开启',
        'ai_optimize': True,
        'ai_smart_note': True,
        'ai_cover_optimize': True,
        'ai_title_optimize': True,
        'max_products_per_plan': 1,
        'max_notes_per_product': 3,
        'max_notes_per_plan': 10,
        'name_template': '{计划包}_{商品ID}_{日期}_{序号}',
    }


def default_r2_config():
    return {
        'ad_mode': AD_MODE_R2,
        'marketing_goal': FIXED_MARKETING_GOAL,
        'delivery_mode': R2_DELIVERY_MODE,
        'default_bid': '4.0',
        'budget_mode': '不限',
        'daily_budget': '',
        'fast_new_customer': False,
        'manual_notes': True,
        'max_products_per_plan': 1,
        'max_notes_per_product': R2_MAX_NOTES_BATCH,
        'max_notes_per_plan': R2_MAX_NOTES_BATCH,
    }


def ad_types_for_scene(scene):
    return AD_TYPES_BY_SCENE.get(scene, AD_TYPES_BY_SCENE['日常销售'])


def promote_goals_for(scene, ad_type):
    return PROMOTE_GOALS_BY_SCENE_AND_AD_TYPE.get((scene, ad_type), DAILY_SALE_GOALS)


def bidding_ways_for_scene(scene):
    return BIDDING_WAYS_BY_SCENE.get(scene, ('控成本投放', '放量投放'))


def has_fast_bid(scene, ad_type):
    return scene in ('日常销售', '新客转化') and ad_type == '通投广告'


def has_bid_input(config):
    if is_r2_mode(config):
        return True
    if config.get('bidding_way') == '放量投放':
        return False
    if config.get('marketing_scene') == '笔记加热' and config.get('ad_type') == '搜索广告':
        return False
    return True


def _positive_number_str(value, field_label, *, allow_empty=False, max_decimals=None, minimum=None, maximum=None):
    text = str(value if value is not None else '').strip()
    if not text:
        if allow_empty:
            return ''
        raise ValueError(f'请填写有效的{field_label}。')
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f'{field_label}必须是大于 0 的数字。') from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f'{field_label}必须大于 0。')
    below_minimum = minimum is not None and amount < minimum
    above_maximum = maximum is not None and amount > maximum
    if below_minimum or above_maximum:
        if minimum is not None and maximum is not None:
            raise ValueError(f'{field_label}须在 {minimum} 到 {maximum} 之间。')
        if below_minimum:
            raise ValueError(f'{field_label}不能小于 {minimum}。')
        raise ValueError(f'{field_label}不能大于 {maximum}。')
    normalized_dec = amount.normalize()
    exponent = normalized_dec.as_tuple().exponent
    if max_decimals is not None and isinstance(exponent, int) and -exponent > max_decimals:
        raise ValueError(f'{field_label}小数点最多 {max_decimals} 位。')
    normalized = format(normalized_dec, 'f')
    return normalized.rstrip('0').rstrip('.') if '.' in normalized else normalized


def is_low_bid(value):
    text = str(value if value is not None else '').strip()
    if not text:
        return False
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return False
    return amount.is_finite() and Decimal('0') < amount < LOW_BID_THRESHOLD


def _int_in_range(value, minimum, maximum, field_label):
    if isinstance(value, bool):
        raise ValueError(f'{field_label}必须是整数。')
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{field_label}必须是整数。') from exc
    if not minimum <= number <= maximum:
        raise ValueError(f'{field_label}须在 {minimum} 到 {maximum} 之间。')
    return number


def validate_package_config(raw):
    if not isinstance(raw, dict):
        raise ValueError('计划包配置格式无效。')
    if raw.get('ad_mode') not in (None, *AD_MODES):
        raise ValueError('当前仅支持标准推广（standard）或全域推广（r2）。')
    if raw.get('delivery_mode') == R2_DELIVERY_MODE or (
        raw.get('ad_mode') == AD_MODE_R2 and raw.get('delivery_mode') in (None, '', R2_DELIVERY_MODE)
    ):
        config = default_r2_config()
        config.update(raw)
        config['ad_mode'] = AD_MODE_R2
        config['delivery_mode'] = R2_DELIVERY_MODE
        config['marketing_goal'] = FIXED_MARKETING_GOAL
        config['default_bid'] = _positive_number_str(
            config.get('default_bid', ''),
            '目标整体ROI',
            allow_empty=False,
            max_decimals=2,
            maximum=Decimal('100'),
        )
        if config['budget_mode'] not in BUDGET_MODES:
            raise ValueError('日预算模式无效。')
        if config['budget_mode'] == '自定义预算':
            config['daily_budget'] = _positive_number_str(
                config.get('daily_budget', ''),
                '日预算',
                max_decimals=2,
                minimum=Decimal('300'),
                maximum=Decimal('999999'),
            )
        else:
            config['daily_budget'] = ''
        config['fast_new_customer'] = bool(config.get('fast_new_customer'))
        config['manual_notes'] = True
        config['max_products_per_plan'] = 1
        config['max_notes_per_product'] = R2_MAX_NOTES_BATCH
        config['max_notes_per_plan'] = R2_MAX_NOTES_BATCH
        return config

    config = default_standard_config()
    config.update(raw)
    config['ad_mode'] = AD_MODE_STANDARD

    # Fixed standard promotion baseline: always verified on the web page during execution.
    config['marketing_goal'] = FIXED_MARKETING_GOAL
    config['marketing_scene'] = FIXED_MARKETING_SCENE
    config['ad_type'] = FIXED_AD_TYPE
    scene = config['marketing_scene']
    ad_type = config['ad_type']
    mode = config['delivery_mode']
    if mode not in DELIVERY_MODES:
        raise ValueError(f'不支持的投放模式：{mode}')
    goal = config['promote_goal']
    if goal not in promote_goals_for(scene, ad_type):
        raise ValueError(f'当前场景与广告类型不支持推广目标「{goal}」。')
    bidding = config['bidding_way']
    if bidding not in bidding_ways_for_scene(scene):
        raise ValueError(f'营销场景「{scene}」不支持投放方式「{bidding}」。')

    if has_bid_input(config):
        config['default_bid'] = _positive_number_str(
            config.get('default_bid', ''),
            '默认出价',
            allow_empty=False,
            max_decimals=2,
        )
    else:
        config['default_bid'] = ''

    for flag in (
        'fast_live', 'fast_search', 'fast_new_customer', 'one_click_boost',
        'smart_notes', 'pin_comment_component', 'ai_optimize', 'ai_smart_note',
        'ai_cover_optimize', 'ai_title_optimize',
    ):
        config[flag] = bool(config.get(flag))
    if not config['ai_optimize']:
        config['ai_smart_note'] = False
        config['ai_cover_optimize'] = False
        config['ai_title_optimize'] = False

    # Delivery time is fixed to default long-term delivery and verified on web.
    config['delivery_time_mode'] = FIXED_DELIVERY_TIME_MODE
    config['start_date'] = ''
    config['end_date'] = ''

    if config['budget_mode'] not in BUDGET_MODES:
        raise ValueError('日预算模式无效。')
    if config['budget_mode'] == '自定义预算':
        config['daily_budget'] = _positive_number_str(
            config.get('daily_budget', ''),
            '日预算',
            max_decimals=2,
        )
        if config['delivery_speed'] not in DELIVERY_SPEEDS:
            raise ValueError('投放速率选项无效。')
    else:
        config['daily_budget'] = ''
        config['delivery_speed'] = '加速投放'

    if config['crowd_mode'] not in CROWD_MODES:
        raise ValueError('当前仅支持智能定向。')
    if config['gender'] not in GENDERS:
        raise ValueError('性别定向选项无效。')
    if config['age_mode'] not in AGE_MODES:
        raise ValueError('年龄定向模式无效。')
    if config['age_mode'] == '自定义':
        ages = [a for a in (config.get('ages') or []) if a in AGE_GROUPS]
        ages = list(dict.fromkeys(ages))
        if not ages:
            raise ValueError('选择自定义年龄时，请至少勾选一个年龄段。')
        config['ages'] = ages
    else:
        config['ages'] = []

    if config['targeting_expansion'] not in EXPANSION_MODES:
        raise ValueError('定向拓展选项无效。')

    max_allowed_products = MAX_PRODUCTS_BY_MODE[mode]
    config['max_products_per_plan'] = _int_in_range(
        config.get('max_products_per_plan', 1),
        1,
        max_allowed_products,
        f'「{mode}」每条计划商品数',
    )
    config['max_notes_per_product'] = _int_in_range(
        config.get('max_notes_per_product', 3),
        1,
        MAX_NOTES_BATCH,
        '每个商品最多笔记数',
    )
    config['max_notes_per_plan'] = _int_in_range(
        config.get('max_notes_per_plan', 10),
        1,
        MAX_NOTES_BATCH,
        '每条计划最多总笔记数',
    )
    template = str(config.get('name_template', '')).strip()
    if not template:
        template = '{计划包}_{商品ID}_{日期}_{序号}'
    config['name_template'] = template
    return config


def _clean_plan_text(name):
    cleaned = re.sub(r'[\r\n\t]+', ' ', str(name or '')).strip()
    return re.sub(r'\s{2,}', ' ', cleaned)


def sanitize_plan_name(name):
    return _clean_plan_text(name)[:MAX_PLAN_NAME_LEN]


def format_plan_name(template, *, package_name, items, config, index, moment=None):
    moment = (moment or datetime.now(BEIJING)).astimezone(BEIJING)
    first = items[0] if items else {}
    product_name = (first.get('product_name') or first.get('product_id') or '').strip()
    if len(items) > 1:
        product_label = f'{product_name}等{len(items)}品'
    else:
        product_label = product_name
    total_notes = sum(len(item.get('note_ids', [])) for item in items)
    seq_text = f'{index:02d}'
    replacements = {
        '{计划包}': package_name.strip(),
        '{商品名}': product_label,
        '{商品ID}': f'{len(items)}品' if len(items) > 1 else first.get('product_id', ''),
        '{场景}': config.get('marketing_scene', ''),
        '{广告类型}': config.get('ad_type', ''),
        '{投放模式}': config.get('delivery_mode', ''),
        '{日期}': moment.strftime('%Y%m%d'),
        '{时间}': moment.strftime('%H%M%S'),
        '{序号}': seq_text,
        '{商品数}': str(len(items)),
        '{笔记数}': str(total_notes),
    }
    raw_template = str(template or '{计划包}_{商品ID}_{日期}_{序号}')

    def render(values):
        out = raw_template
        for token, value in values.items():
            out = out.replace(token, value)
        return _clean_plan_text(out)

    cleaned = render(replacements)
    if len(cleaned) > MAX_PLAN_NAME_LEN:
        shrunk = dict(replacements)
        for key in ('{商品名}', '{计划包}'):
            if len(cleaned) <= MAX_PLAN_NAME_LEN:
                break
            if key in raw_template and shrunk[key]:
                overflow = len(cleaned) - MAX_PLAN_NAME_LEN
                keep = max(0, len(shrunk[key]) - overflow)
                shrunk[key] = shrunk[key][:keep].rstrip('_- ')
                cleaned = render(shrunk)
        if len(cleaned) > MAX_PLAN_NAME_LEN and '{序号}' in raw_template:
            suffix = f'_{seq_text}'
            head = cleaned[:MAX_PLAN_NAME_LEN - len(suffix)].rstrip('_- ')
            cleaned = f'{head}{suffix}' if head else seq_text

    result = sanitize_plan_name(cleaned)
    if not result:
        result = sanitize_plan_name(f"{config.get('marketing_scene', '标准推广')}_{moment:%Y%m%d}_{seq_text}")
    return result


def build_plan_preview(
    package_name,
    config,
    entries,
    *,
    max_products_per_plan=None,
    max_notes_per_product=None,
    max_notes_per_plan=None,
    promoted_notes=None,
    skip_promoted=False,
    moment=None,
):
    validated = validate_package_config(config)
    mode = validated['delivery_mode']
    prod_limit = (
        validated['max_products_per_plan']
        if max_products_per_plan is None
        else _int_in_range(max_products_per_plan, 1, MAX_PRODUCTS_BY_MODE[mode], f'「{mode}」每条计划商品数')
    )
    per_prod_notes = (
        validated['max_notes_per_product']
        if max_notes_per_product is None
        else _int_in_range(max_notes_per_product, 1, MAX_NOTES_BATCH, '每个商品最多笔记数')
    )
    plan_note_limit = (
        validated['max_notes_per_plan']
        if max_notes_per_plan is None
        else _int_in_range(max_notes_per_plan, 1, MAX_NOTES_BATCH, '每条计划最多总笔记数')
    )
    effective_per_prod = min(per_prod_notes, plan_note_limit)
    promoted = set(promoted_notes or ())

    grouped = {}
    product_names = {}
    seen_pairs = set()
    for entry in entries:
        product_id = str(entry.get('product_id') or '').strip()
        note_id = str(entry.get('note_id') or '').strip()
        if not NOTE_ID.fullmatch(product_id) or not NOTE_ID.fullmatch(note_id):
            continue
        pair = (product_id, note_id)
        if skip_promoted and (pair in promoted or note_id in promoted):
            continue
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        name = str(entry.get('product_name') or '').strip()
        if product_id not in product_names or (name and not product_names[product_id]):
            product_names[product_id] = name
        grouped.setdefault(product_id, []).append(note_id)

    # Split each product's notes into chunks of effective_per_prod.
    chunks = []
    for product_id, note_ids in grouped.items():
        for start in range(0, len(note_ids), effective_per_prod):
            chunks.append({
                'product_id': product_id,
                'product_name': product_names.get(product_id, ''),
                'note_ids': note_ids[start:start + effective_per_prod],
            })

    # Pack chunks into plans without duplicating product_id inside one plan.
    buckets = []
    for chunk in chunks:
        placed = False
        for bucket in buckets:
            bucket_products = {item['product_id'] for item in bucket}
            bucket_notes = sum(len(item['note_ids']) for item in bucket)
            if (
                chunk['product_id'] not in bucket_products
                and len(bucket) < prod_limit
                and bucket_notes + len(chunk['note_ids']) <= plan_note_limit
            ):
                bucket.append(chunk)
                placed = True
                break
        if not placed:
            buckets.append([chunk])

    stamp = (moment or datetime.now(BEIJING)).astimezone(BEIJING)
    plans = []
    for index, items in enumerate(buckets, 1):
        plan_name = format_plan_name(
            validated['name_template'],
            package_name=package_name,
            items=items,
            config=validated,
            index=index,
            moment=stamp,
        )
        plans.append({
            'position': index,
            'plan_name': plan_name,
            'bid': validated['default_bid'] if has_bid_input(validated) else '',
            'items': deepcopy(items),
            'product_count': len(items),
            'note_count': sum(len(item['note_ids']) for item in items),
        })
    return plans


def build_plus_plan_preview(
    package_name,
    config,
    entries,
    *,
    strategy=PLUS_STRATEGY_SPLIT,
    notes_per_plan=3,
    max_plans_per_product=PLUS_MAX_PLANS_PER_PRODUCT,
    promoted_notes=None,
    skip_promoted=False,
    existing_plus_plan_counts=None,
    moment=None,
):
    """Build 托管plus standard ad plans (strictly 1 product per plan, max 5 plans per product)."""
    validated = validate_package_config(config)
    if validated['delivery_mode'] != '托管plus':
        raise ValueError('仅「托管plus」计划包可使用托管plus专属拆分规则。')
    if strategy not in PLUS_STRATEGIES:
        raise ValueError(f'不支持的托管plus搭建方式：{strategy}')

    if strategy == PLUS_STRATEGY_SPLIT:
        chunk_size = _int_in_range(notes_per_plan, 1, MAX_NOTES_BATCH, '每条计划放几篇笔记')
        plan_cap = _int_in_range(
            max_plans_per_product,
            1,
            PLUS_MAX_PLANS_PER_PRODUCT,
            '单品最多建几条计划',
        )
    else:
        chunk_size = MAX_NOTES_BATCH
        plan_cap = 1

    promoted = set(promoted_notes or ())
    existing_counts = dict(existing_plus_plan_counts or {})

    grouped = {}
    product_names = {}
    seen_pairs = set()
    for entry in entries:
        product_id = str(entry.get('product_id') or '').strip()
        note_id = str(entry.get('note_id') or '').strip()
        if not NOTE_ID.fullmatch(product_id) or not NOTE_ID.fullmatch(note_id):
            continue
        pair = (product_id, note_id)
        if skip_promoted and (pair in promoted or note_id in promoted):
            continue
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        name = str(entry.get('product_name') or '').strip()
        if product_id not in product_names or (name and not product_names[product_id]):
            product_names[product_id] = name
        grouped.setdefault(product_id, []).append(note_id)

    stamp = (moment or datetime.now(BEIJING)).astimezone(BEIJING)
    plans = []
    warnings = []
    overflow = []
    position = 0

    for product_id, note_ids in grouped.items():
        product_name = product_names.get(product_id, '')
        label = product_name or product_id[-6:]
        if strategy == PLUS_STRATEGY_SINGLE:
            selected_chunks = [note_ids[:MAX_NOTES_BATCH]]
            leftover = note_ids[MAX_NOTES_BATCH:]
            if leftover:
                overflow.append({
                    'product_id': product_id,
                    'product_name': product_name,
                    'note_ids': list(leftover),
                })
                warnings.append(
                    f'商品「{label}」超过单计划 {MAX_NOTES_BATCH} 篇上限，剩余 {len(leftover)} 篇未排入（已保留勾选）'
                )
        else:
            all_chunks = [
                note_ids[start:start + chunk_size]
                for start in range(0, len(note_ids), chunk_size)
            ]
            selected_chunks = all_chunks[:plan_cap]
            leftover = [nid for chunk in all_chunks[plan_cap:] for nid in chunk]
            if leftover:
                overflow.append({
                    'product_id': product_id,
                    'product_name': product_name,
                    'note_ids': list(leftover),
                })
                warnings.append(
                    f'商品「{label}」已达单品最多 {plan_cap} 条计划上限，剩余 {len(leftover)} 篇笔记未排入（已保留勾选供下次搭建）'
                )

        existing = int(existing_counts.get(product_id, 0) or 0)
        planned_for_product = len(selected_chunks)
        if existing > 0 and existing + planned_for_product > PLUS_MAX_PLANS_PER_PRODUCT:
            warnings.append(
                f'提醒：商品「{label}」本地记录已发布过 {existing} 条托管plus计划，本次再建 {planned_for_product} 条可能超过平台 {PLUS_MAX_PLANS_PER_PRODUCT} 条上限（如网页已删除旧计划可忽略）'
            )

        for chunk_notes in selected_chunks:
            position += 1
            items = [{
                'product_id': product_id,
                'product_name': product_name,
                'note_ids': list(chunk_notes),
            }]
            plan_name = format_plan_name(
                validated['name_template'],
                package_name=package_name,
                items=items,
                config=validated,
                index=position,
                moment=stamp,
            )
            plans.append({
                'position': position,
                'plan_name': plan_name,
                'bid': validated['default_bid'] if has_bid_input(validated) else '',
                'items': deepcopy(items),
                'product_count': 1,
                'note_count': len(chunk_notes),
            })

    return {
        'plans': plans,
        'warnings': warnings,
        'overflow': overflow,
    }


def build_r2_plan_preview(
    package_name,
    config,
    entries,
    *,
    promoted_notes=None,
    skip_promoted=False,
    existing_r2_product_ids=None,
    remote_r2_plans=None,
    moment=None,
):
    """Build 全域推广 (R2) plans (strictly 1 product per plan, max 200 notes per plan)."""
    validated = validate_package_config(config)
    if validated['delivery_mode'] != R2_DELIVERY_MODE:
        raise ValueError('仅「全域推广」计划包可使用全域推广拆分规则。')

    grouped, product_names = _group_entries_by_product(
        entries,
        promoted_notes=promoted_notes,
        skip_promoted=skip_promoted,
    )
    active_remote_products = set()
    for raw_plan in remote_r2_plans or ():
        if not is_remote_plan_appendable(raw_plan):
            continue
        norm = _normalize_remote_plan_entry(raw_plan)
        if norm and norm['delivery_mode'] == R2_DELIVERY_MODE:
            active_remote_products.update(norm['product_ids'])
    local_r2_products = {
        str(pid).strip() for pid in (existing_r2_product_ids or ()) if NOTE_ID.fullmatch(str(pid).strip())
    }

    plans = []
    warnings = []
    overflow = []
    position = 0
    for product_id, note_ids in grouped.items():
        product_name = product_names.get(product_id, '')
        label = product_name or product_id[-6:]
        selected_notes = note_ids[:R2_MAX_NOTES_BATCH]
        leftover = note_ids[R2_MAX_NOTES_BATCH:]
        if leftover:
            overflow.append({
                'product_id': product_id,
                'product_name': product_name,
                'note_ids': list(leftover),
            })
            warnings.append(
                f'商品「{label}」超过全域单计划 {R2_MAX_NOTES_BATCH} 篇上限，剩余 {len(leftover)} 篇未排入（已保留勾选）'
            )

        if product_id in active_remote_products:
            warnings.append(
                f'提醒：商品「{label}」已有线上在投全域计划，全域同商品仅允许 1 条在投计划，建议改用「已有计划加笔记」（如线上已删旧计划可忽略）'
            )
        elif product_id in local_r2_products:
            warnings.append(
                f'提醒：商品「{label}」本地记录已发布过全域计划，全域同商品仅允许 1 条在投计划（如线上已删旧计划可忽略）'
            )

        position += 1
        items = [{
            'product_id': product_id,
            'product_name': product_name,
            'note_ids': list(selected_notes),
        }]
        plans.append({
            'position': position,
            'plan_name': sanitize_plan_name(f'全域_{label}'),
            'bid': validated['default_bid'],
            'items': deepcopy(items),
            'product_count': 1,
            'note_count': len(selected_notes),
        })

    return {
        'plans': plans,
        'warnings': warnings,
        'overflow': overflow,
    }


def normalize_remote_delivery_mode(value):
    """Normalize Chengfeng delivery mode strings to '托管plus', '托管', '全域推广', or ''."""
    compact_val = re.sub(r'\s+', '', str(value or '')).lower()
    if compact_val == '托管plus':
        return '托管plus'
    if compact_val == '托管':
        return '托管'
    if compact_val in ('全域推广', '全域', 'r2', '简单投', '全站推广'):
        return R2_DELIVERY_MODE
    return ''


def _group_entries_by_product(entries, *, promoted_notes=None, skip_promoted=False):
    promoted = set(promoted_notes or ())
    grouped = {}
    product_names = {}
    seen_pairs = set()
    for entry in entries:
        product_id = str(entry.get('product_id') or '').strip()
        note_id = str(entry.get('note_id') or '').strip()
        if not NOTE_ID.fullmatch(product_id) or not NOTE_ID.fullmatch(note_id):
            continue
        pair = (product_id, note_id)
        if skip_promoted and (pair in promoted or note_id in promoted):
            continue
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        name = str(entry.get('product_name') or '').strip()
        if product_id not in product_names or (name and not product_names[product_id]):
            product_names[product_id] = name
        grouped.setdefault(product_id, []).append(note_id)
    return grouped, product_names


def build_managed_plan_preview(
    package_name,
    config,
    entries,
    *,
    strategy=MANAGED_STRATEGY_MULTI,
    notes_per_plan=3,
    max_products_per_plan=MANAGED_MAX_PRODUCTS,
    max_notes_per_product=0,
    promoted_notes=None,
    skip_promoted=False,
    moment=None,
):
    """Build standard 「托管」 plans for multi-product packing, single-product all-in, or unlimited splits."""
    validated = validate_package_config(config)
    if validated['delivery_mode'] != '托管':
        raise ValueError('仅「托管」计划包可使用普通托管拆分规则。')
    if strategy not in MANAGED_STRATEGIES:
        raise ValueError(f'不支持的托管搭建方式：{strategy}')

    grouped, product_names = _group_entries_by_product(
        entries,
        promoted_notes=promoted_notes,
        skip_promoted=skip_promoted,
    )
    warnings = []
    buckets = []

    if strategy == MANAGED_STRATEGY_SINGLE_ALL:
        for product_id, note_ids in grouped.items():
            product_name = product_names.get(product_id, '')
            label = product_name or product_id[-6:]
            chunks = [
                note_ids[start:start + MAX_NOTES_BATCH]
                for start in range(0, len(note_ids), MAX_NOTES_BATCH)
            ]
            if len(chunks) > 1:
                warnings.append(
                    f'商品「{label}」所选笔记超过单计划 {MAX_NOTES_BATCH} 篇上限，已自动拆分为 {len(chunks)} 条计划'
                )
            for chunk_notes in chunks:
                buckets.append([{
                    'product_id': product_id,
                    'product_name': product_name,
                    'note_ids': list(chunk_notes),
                }])
    elif strategy == MANAGED_STRATEGY_SINGLE_SPLIT:
        chunk_size = _int_in_range(notes_per_plan, 1, MAX_NOTES_BATCH, '每条放几篇')
        for product_id, note_ids in grouped.items():
            product_name = product_names.get(product_id, '')
            for start in range(0, len(note_ids), chunk_size):
                buckets.append([{
                    'product_id': product_id,
                    'product_name': product_name,
                    'note_ids': list(note_ids[start:start + chunk_size]),
                }])
    else:
        prod_limit = _int_in_range(max_products_per_plan, 1, MANAGED_MAX_PRODUCTS, '每条最多商品数')
        per_prod = (
            MAX_NOTES_BATCH
            if not max_notes_per_product
            else _int_in_range(max_notes_per_product, 1, MAX_NOTES_BATCH, '每品最多几篇')
        )
        chunks = []
        for product_id, note_ids in grouped.items():
            product_name = product_names.get(product_id, '')
            label = product_name or product_id[-6:]
            prod_chunks = [
                note_ids[start:start + per_prod]
                for start in range(0, len(note_ids), per_prod)
            ]
            if len(prod_chunks) > 1:
                warnings.append(
                    f'商品「{label}」勾选 {len(note_ids)} 篇笔记（超过单品上限 {per_prod} 篇），已拆入 {len(prod_chunks)} 条计划'
                )
            for chunk_notes in prod_chunks:
                chunks.append({
                    'product_id': product_id,
                    'product_name': product_name,
                    'note_ids': list(chunk_notes),
                })

        for chunk in chunks:
            placed = False
            for bucket in buckets:
                bucket_products = {item['product_id'] for item in bucket}
                bucket_notes = sum(len(item['note_ids']) for item in bucket)
                if (
                    chunk['product_id'] not in bucket_products
                    and len(bucket) < prod_limit
                    and bucket_notes + len(chunk['note_ids']) <= MAX_NOTES_BATCH
                ):
                    bucket.append(chunk)
                    placed = True
                    break
            if not placed:
                buckets.append([chunk])

        if len(buckets) > 1 and not warnings:
            warnings.append(
                f'所选商品或笔记超出单条托管计划上限（最多 {prod_limit} 品 / {MAX_NOTES_BATCH} 篇），已自动顺延拆分为 {len(buckets)} 条计划'
            )

    stamp = (moment or datetime.now(BEIJING)).astimezone(BEIJING)
    plans = []
    for position, items in enumerate(buckets, 1):
        plan_name = format_plan_name(
            validated['name_template'],
            package_name=package_name,
            items=items,
            config=validated,
            index=position,
            moment=stamp,
        )
        plans.append({
            'position': position,
            'plan_name': plan_name,
            'bid': validated['default_bid'] if has_bid_input(validated) else '',
            'items': deepcopy(items),
            'product_count': len(items),
            'note_count': sum(len(item['note_ids']) for item in items),
        })

    return {
        'plans': plans,
        'warnings': warnings,
    }


def _remote_plan_status_rank(plan):
    status = str(plan.get('status') or '').strip()
    if status == '有效':
        return 0
    if any(token in status for token in ('暂停', '预算不足', '审核')):
        return 1
    return 2


def _rank_candidate_plans(plans):
    # Effective plans first, then newest created_at / largest numeric remote_plan_id first.
    def _recency_key(plan):
        rid = str(plan.get('remote_plan_id') or '').strip()
        num_rid = int(rid) if rid.isdigit() else 0
        return (str(plan.get('created_at') or ''), num_rid, rid)

    ordered = sorted(plans, key=_recency_key, reverse=True)
    return sorted(ordered, key=_remote_plan_status_rank)


def _normalize_remote_plan_entry(raw_plan):
    rid = str(raw_plan.get('remote_plan_id') or '').strip()
    mode = normalize_remote_delivery_mode(raw_plan.get('delivery_mode') or '托管plus')
    if not REMOTE_PLAN_ID.fullmatch(rid) or not mode:
        return None
    raw_pids = raw_plan.get('product_ids') or ()
    product_ids = list(dict.fromkeys(
        str(p).strip() for p in raw_pids if NOTE_ID.fullmatch(str(p).strip())
    ))
    primary_pid = str(raw_plan.get('product_id') or '').strip()
    if NOTE_ID.fullmatch(primary_pid) and primary_pid not in product_ids:
        product_ids.insert(0, primary_pid)

    raw_pnotes = raw_plan.get('product_notes')
    product_notes = {}
    if isinstance(raw_pnotes, dict):
        for raw_p, raw_nids in raw_pnotes.items():
            p = str(raw_p).strip()
            if not NOTE_ID.fullmatch(p):
                continue
            valid_nids = list(dict.fromkeys(
                str(n).strip() for n in (raw_nids or ()) if NOTE_ID.fullmatch(str(n).strip())
            ))
            product_notes[p] = valid_nids
            if p not in product_ids:
                product_ids.append(p)

    existing_ids = list(dict.fromkeys(
        str(n).strip()
        for n in (
            *(raw_plan.get('note_ids') or ()),
            *(nid for nids in product_notes.values() for nid in nids),
        )
        if NOTE_ID.fullmatch(str(n).strip())
    ))
    if len(product_ids) == 1 and product_ids[0] not in product_notes and existing_ids:
        product_notes[product_ids[0]] = list(existing_ids)

    note_count = max(len(existing_ids), int(raw_plan.get('note_count') or 0))
    return {
        'remote_plan_id': rid,
        'plan_name': _clean_plan_text(raw_plan.get('plan_name') or ''),
        'product_id': product_ids[0] if product_ids else '',
        'product_ids': product_ids,
        'product_count': len(product_ids),
        'product_name': str(raw_plan.get('product_name') or '').strip(),
        'product_notes': product_notes,
        'delivery_mode': mode,
        'status': str(raw_plan.get('status') or '').strip(),
        'note_ids': existing_ids,
        'note_count': note_count,
        'edit_url': sanitize_ad_edit_url(raw_plan.get('edit_url'), rid, delivery_mode=mode),
        'created_at': str(raw_plan.get('created_at') or '').strip(),
    }


def _appendable_remote_plans(remote_plans, target_mode):
    plans = {}
    for raw_plan in remote_plans or ():
        if not raw_plan or not is_remote_plan_appendable(raw_plan):
            continue
        plan = _normalize_remote_plan_entry(raw_plan)
        if plan and plan['delivery_mode'] == target_mode and plan['product_ids']:
            plans[plan['remote_plan_id']] = plan
    return _rank_candidate_plans(plans.values())


def _index_remote_plans_by_product(plans):
    by_product = {}
    for plan in plans:
        for product_id in plan['product_ids']:
            by_product.setdefault(product_id, []).append(plan)
    return by_product


def classify_entries_by_remote_plans(entries, remote_plans, *, delivery_mode='托管plus'):
    target_mode = normalize_remote_delivery_mode(delivery_mode) or '托管plus'
    remote_by_product = _index_remote_plans_by_product(_appendable_remote_plans(remote_plans, target_mode))
    grouped, product_names = _group_entries_by_product(entries)
    append_entries = []
    create_entries = []
    for product_id, note_ids in grouped.items():
        destination = append_entries if product_id in remote_by_product else create_entries
        destination.extend(
            {'product_id': product_id, 'product_name': product_names[product_id], 'note_id': note_id}
            for note_id in note_ids
        )
    return {
        'append_entries': append_entries,
        'create_entries': create_entries,
        'remote_by_product': remote_by_product,
    }


def build_append_preview(
    entries,
    remote_plans,
    *,
    delivery_mode='托管plus',
    promoted_notes=None,
    skip_promoted=False,
):
    """Match selected product-bound notes to synced remote plans filtered by delivery_mode."""
    target_mode = normalize_remote_delivery_mode(delivery_mode) or '托管plus'
    note_limit = max_notes_for_mode(target_mode)
    grouped, product_names = _group_entries_by_product(
        entries,
        promoted_notes=promoted_notes,
        skip_promoted=skip_promoted,
    )

    normalized_plans = _appendable_remote_plans(remote_plans, target_mode)
    candidates_by_product = _index_remote_plans_by_product(normalized_plans)

    expandable_plans = (
        [p for p in normalized_plans if p['product_count'] < MANAGED_MAX_PRODUCTS]
        if target_mode == '托管'
        else []
    )

    tasks = []
    warnings = []
    overflow = []
    position = 0
    for product_id, note_ids in grouped.items():
        product_name = product_names.get(product_id, '')
        label = product_name or product_id[-6:]
        candidates = candidates_by_product.get(product_id, [])
        if not candidates:
            if target_mode == '托管' and expandable_plans:
                capped_notes = note_ids[:note_limit]
                position += 1
                tasks.append({
                    'position': position,
                    'match_status': 'manual_select',
                    'delivery_mode': '托管',
                    'remote_plan_id': '',
                    'plan_name': '',
                    'remote_status': '',
                    'edit_url': '',
                    'existing_product_count': 0,
                    'existing_product_ids': [],
                    'existing_note_count': 0,
                    'existing_note_ids': [],
                    'is_new_product': True,
                    'candidate_plans': deepcopy(expandable_plans),
                    'requested_note_ids': list(note_ids),
                    'skipped_existing_count': 0,
                    'items': [{
                        'product_id': product_id,
                        'product_name': product_name,
                        'note_ids': list(capped_notes),
                    }],
                    'product_count': 1,
                    'note_count': len(capped_notes),
                })
                warnings.append(
                    f'商品「{label}」未命中已有托管计划，可在下拉框手动选择未满 {MANAGED_MAX_PRODUCTS} 品的托管计划加入'
                )
                if len(note_ids) > note_limit:
                    overflow.append({
                        'product_id': product_id, 'product_name': product_name, 'note_ids': note_ids[note_limit:],
                    })
                    warnings.append(
                        f'商品「{label}」本次待加笔记超过单次上限 {note_limit} 篇，已自动截断为前 {note_limit} 篇（剩余 {len(note_ids) - note_limit} 篇保留勾选供下次追加）'
                    )
                continue

            position += 1
            tasks.append({
                'position': position,
                'match_status': 'missing',
                'delivery_mode': target_mode,
                'remote_plan_id': '',
                'plan_name': '',
                'remote_status': '',
                'edit_url': '',
                'existing_product_count': 0,
                'existing_product_ids': [],
                'existing_note_count': 0,
                'existing_note_ids': [],
                'is_new_product': False,
                'candidate_plans': [],
                'requested_note_ids': list(note_ids),
                'skipped_existing_count': 0,
                'items': [{
                    'product_id': product_id,
                    'product_name': product_name,
                    'note_ids': list(note_ids),
                }],
                'product_count': 1,
                'note_count': len(note_ids),
            })
            warnings.append(f'商品「{label}」未找到已同步的线上{target_mode}计划，请先同步在投计划或切回新建')
            continue

        selected = candidates[0]
        existing_set = set(selected['note_ids'])
        fresh_notes = [nid for nid in note_ids if nid not in existing_set]
        skipped_existing = len(note_ids) - len(fresh_notes)

        if not fresh_notes:
            requested = set(note_ids)
            if all(requested.issubset(candidate['note_ids']) for candidate in candidates[1:]):
                target = f'线上计划「{selected["plan_name"]}」' if len(candidates) == 1 else '每条候选线上计划'
                warnings.append(f'商品「{label}」所选 {len(note_ids)} 篇笔记已全部在{target}中，已自动跳过')
                continue

        if skipped_existing > 0:
            warnings.append(
                f'商品「{label}」有 {skipped_existing} 篇笔记已在线上计划「{selected["plan_name"]}」中，已自动去重'
            )

        capped_notes = fresh_notes[:note_limit]
        if len(fresh_notes) > note_limit:
            overflow.append({
                'product_id': product_id, 'product_name': product_name, 'note_ids': fresh_notes[note_limit:],
            })
            warnings.append(
                f'商品「{label}」本次待加笔记超过单次上限 {note_limit} 篇，已自动截断为前 {note_limit} 篇（剩余 {len(fresh_notes) - note_limit} 篇保留勾选供下次追加）'
            )

        if selected['note_count'] + len(capped_notes) > note_limit:
            warnings.append(
                f'提醒：商品「{label}」线上计划已有 {selected["note_count"]} 篇笔记，本次再加 {len(capped_notes)} 篇可能超过单计划 {note_limit} 篇上限'
            )

        position += 1
        tasks.append({
            'position': position,
            'match_status': 'multiple' if len(candidates) > 1 else 'matched',
            'delivery_mode': target_mode,
            'remote_plan_id': selected['remote_plan_id'],
            'plan_name': selected['plan_name'],
            'remote_status': selected['status'],
            'edit_url': selected['edit_url'],
            'existing_product_count': selected['product_count'],
            'existing_product_ids': list(selected['product_ids']),
            'existing_note_count': selected['note_count'],
            'existing_note_ids': list(selected['note_ids']),
            'is_new_product': False,
            'candidate_plans': deepcopy(candidates),
            'requested_note_ids': list(note_ids),
            'skipped_existing_count': skipped_existing,
            'items': [{
                'product_id': product_id,
                'product_name': product_name or selected['product_name'],
                'note_ids': list(capped_notes),
            }],
            'product_count': 1,
            'note_count': len(capped_notes),
        })

    return {
        'plans': tasks,
        'warnings': warnings,
        'overflow': overflow,
    }


def build_smart_plan_preview(
    package_name,
    config,
    entries,
    remote_plans,
    *,
    plus_strategy=PLUS_STRATEGY_SPLIT,
    plus_notes_per_plan=3,
    plus_max_plans=PLUS_MAX_PLANS_PER_PRODUCT,
    managed_strategy=MANAGED_STRATEGY_MULTI,
    managed_notes_per_plan=3,
    managed_max_products=MANAGED_MAX_PRODUCTS,
    managed_notes_per_product=0,
    existing_plus_plan_counts=None,
    existing_r2_product_ids=None,
    promoted_notes=None,
    skip_promoted=False,
    moment=None,
):
    validated = validate_package_config(config)
    mode = validated['delivery_mode']
    remote_plans = list(remote_plans or ())
    split = classify_entries_by_remote_plans(entries, remote_plans, delivery_mode=mode)
    note_filter = {'promoted_notes': promoted_notes, 'skip_promoted': skip_promoted}
    append = build_append_preview(split['append_entries'], remote_plans, delivery_mode=mode, **note_filter)
    create = {'plans': [], 'warnings': [], 'overflow': []}
    new_entries = split['create_entries']
    if new_entries:
        args = (package_name, validated, new_entries)
        options = {**note_filter, 'moment': moment}
        if mode == R2_DELIVERY_MODE:
            create = build_r2_plan_preview(
                *args, **options, existing_r2_product_ids=existing_r2_product_ids, remote_r2_plans=remote_plans,
            )
        elif mode == '托管plus':
            create = build_plus_plan_preview(
                *args, **options, strategy=plus_strategy, notes_per_plan=plus_notes_per_plan,
                max_plans_per_product=plus_max_plans, existing_plus_plan_counts=existing_plus_plan_counts,
            )
        else:
            create = build_managed_plan_preview(
                *args, **options, strategy=managed_strategy, notes_per_plan=managed_notes_per_plan,
                max_products_per_plan=managed_max_products, max_notes_per_product=managed_notes_per_product,
            )
    tasks = [
        {**plan, 'task_action': action}
        for action, preview in ((BATCH_ACTION_APPEND, append), (BATCH_ACTION_CREATE, create))
        for plan in preview['plans']
    ]
    for position, task in enumerate(tasks, 1):
        task['position'] = position
    return {
        'plans': tasks,
        'warnings': append['warnings'] + create['warnings'],
        'overflow': append['overflow'] + create.get('overflow', []),
        'append_count': sum(bool(plan['note_count']) for plan in append['plans']),
        'create_count': len(create['plans']),
    }


def merge_append_tasks(tasks, *, delivery_mode='托管plus', remote_plans_by_id=None):
    """Group checked per-product append tasks by target remote_plan_id and enforce mode limits."""
    mode = normalize_remote_delivery_mode(delivery_mode) or '托管plus'
    note_limit = max_notes_for_mode(mode)
    remote_map = dict(remote_plans_by_id or {})
    grouped = {}
    order = []

    for task in tasks or ():
        rid = str(task.get('remote_plan_id') or '').strip()
        if not REMOTE_PLAN_ID.fullmatch(rid):
            raise ValueError('存在未选择有效目标线上计划的勾选任务。')
        entry = grouped.get(rid)
        if entry is None:
            entry = {
                'remote_plan_id': rid,
                'plan_name': _clean_plan_text(task.get('plan_name') or '') or f'计划 {rid}',
                'edit_url': sanitize_ad_edit_url(task.get('edit_url'), rid, delivery_mode=mode),
                'items_by_pid': {},
                'existing_product_ids': set(
                    str(p).strip()
                    for p in (task.get('existing_product_ids') or ())
                    if NOTE_ID.fullmatch(str(p).strip())
                ),
                'row_indices': [],
            }
            grouped[rid] = entry
            order.append(rid)

        if task.get('row_index') is not None:
            entry['row_indices'].append(task['row_index'])
        for ridx in task.get('row_indices') or ():
            if ridx is not None:
                entry['row_indices'].append(ridx)
        for pid in task.get('existing_product_ids') or ():
            clean_pid = str(pid).strip()
            if NOTE_ID.fullmatch(clean_pid):
                entry['existing_product_ids'].add(clean_pid)

        for item in task.get('items') or ():
            pid = str(item.get('product_id') or '').strip()
            if not NOTE_ID.fullmatch(pid):
                raise ValueError('追加任务包含无效的商品 ID。')
            nids = [str(n).strip() for n in (item.get('note_ids') or ()) if NOTE_ID.fullmatch(str(n).strip())]
            if not nids:
                continue
            bucket = entry['items_by_pid'].get(pid)
            if bucket is None:
                entry['items_by_pid'][pid] = {
                    'product_id': pid,
                    'product_name': str(item.get('product_name') or '').strip(),
                    'note_ids': list(dict.fromkeys(nids)),
                }
            else:
                if not bucket['product_name'] and item.get('product_name'):
                    bucket['product_name'] = str(item['product_name']).strip()
                bucket['note_ids'] = list(dict.fromkeys([*bucket['note_ids'], *nids]))

    merged_tasks = []
    for rid in order:
        entry = grouped[rid]
        items = list(entry['items_by_pid'].values())
        if not items:
            continue
        remote_rec = remote_map.get(rid) or {}
        remote_pids = {
            str(p).strip()
            for p in (remote_rec.get('product_ids') or ())
            if NOTE_ID.fullmatch(str(p).strip())
        }
        if not remote_pids and NOTE_ID.fullmatch(str(remote_rec.get('product_id') or '').strip()):
            remote_pids.add(str(remote_rec['product_id']).strip())
        existing_pids = remote_pids or entry['existing_product_ids']

        new_pids = [it['product_id'] for it in items if it['product_id'] not in existing_pids]
        if mode in ('托管plus', R2_DELIVERY_MODE):
            if len(items) != 1:
                raise ValueError(f'{mode}计划「{entry["plan_name"]}」仅支持单商品追加。')
            if existing_pids and new_pids:
                raise ValueError(f'{mode}计划「{entry["plan_name"]}」不支持追加新商品。')
        else:
            total_after = len(existing_pids) + len(new_pids)
            if total_after > MANAGED_MAX_PRODUCTS:
                raise ValueError(
                    f'线上托管计划「{entry["plan_name"]}」已有 {len(existing_pids)} 个商品，'
                    f'加上本次新增的 {len(new_pids)} 个商品后将达 {total_after} 个，超出上限 {MANAGED_MAX_PRODUCTS} 个。'
                )

        total_notes = sum(len(it['note_ids']) for it in items)
        if total_notes > note_limit:
            raise ValueError(
                f'线上计划「{entry["plan_name"]}」本次合并后待追加笔记共 {total_notes} 篇，超出单次上限 {note_limit} 篇。'
            )

        deduped_rows = list(dict.fromkeys(entry['row_indices']))
        merged_tasks.append({
            'row_index': deduped_rows[0] if deduped_rows else None,
            'row_indices': deduped_rows,
            'remote_plan_id': rid,
            'plan_name': entry['plan_name'],
            'edit_url': entry['edit_url'],
            'items': items,
            'note_count': total_notes,
            'product_count': len(items),
        })
    return merged_tasks


class QianfanAds:
    def __init__(self, library):
        self.library = library
        self.db = library.db

    def list_packages(self):
        records = self.library.query('SELECT * FROM qianfan_ad_packages ORDER BY updated DESC, name')
        for record in records:
            record['config'] = json.loads(record['config'])
        return records

    def get_package(self, package_id):
        found = self.library.query('SELECT * FROM qianfan_ad_packages WHERE id=?', (package_id,))
        if not found:
            return None
        record = found[0]
        record['config'] = json.loads(record['config'])
        return record

    def save_package(self, name, config, *, package_id=None):
        title = str(name or '').strip()
        if not title:
            raise ValueError('请输入计划包名称。')
        if len(title) > 60:
            raise ValueError('计划包名称不能超过 60 个字符。')
        validated = validate_package_config(config)
        stamp = now()
        key = package_id or uuid4().hex

        def save(c):
            existing = c.execute(
                'SELECT id FROM qianfan_ad_packages WHERE name=? AND id!=?',
                (title, key),
            ).fetchone()
            if existing:
                raise ValueError(f'已存在名为「{title}」的计划包，请更换名称。')
            if package_id and c.execute('SELECT 1 FROM qianfan_ad_packages WHERE id=?', (package_id,)).fetchone():
                c.execute(
                    'UPDATE qianfan_ad_packages SET name=?, ad_mode=?, config=?, updated=? WHERE id=?',
                    (title, validated['ad_mode'], encode(validated), stamp, package_id),
                )
            else:
                c.execute(
                    'INSERT INTO qianfan_ad_packages(id,name,ad_mode,config,created,updated) VALUES (?,?,?,?,?,?)',
                    (key, title, validated['ad_mode'], encode(validated), stamp, stamp),
                )
            return key

        return self.db.submit(save).result()

    def duplicate_package(self, package_id):
        source = self.get_package(package_id)
        if not source:
            raise ValueError('找不到要复制的计划包。')
        existing = {row['name'] for row in self.library.query('SELECT name FROM qianfan_ad_packages')}
        base = source['name']

        def make_name(tag):
            prefix = base[:max(1, 60 - len(tag))].rstrip('_- ')
            return f'{prefix}{tag}' if prefix else tag.lstrip('-')

        candidate = make_name('-副本')
        suffix = 2
        while candidate in existing:
            candidate = make_name(f'-副本{suffix}')
            suffix += 1
        return self.save_package(candidate, source['config'])

    def delete_package(self, package_id):
        def remove(c):
            c.execute('DELETE FROM qianfan_ad_packages WHERE id=?', (package_id,))

        self.db.submit(remove).result()

    def promoted_note_counts_by_mode(self):
        records = self.library.query(
            '''SELECT pn.product_id, pn.note_id, pn.plan_id, p.remote_plan_id, b.package_snapshot
               FROM qianfan_ad_plan_notes pn
               JOIN qianfan_ad_plans p ON p.id = pn.plan_id
               JOIN qianfan_ad_batches b ON b.id = p.batch_id
               WHERE p.state = 'published' '''
        )
        seen_by_mode = {}
        for row in records:
            try:
                snap = json.loads(row['package_snapshot'] or '{}')
            except ValueError:
                snap = {}
            mode = normalize_remote_delivery_mode(snap.get('delivery_mode')) or '托管plus'
            key = (row['product_id'], row['note_id'])
            bucket = seen_by_mode.setdefault(key, {'托管plus': set(), '托管': set(), R2_DELIVERY_MODE: set()})
            plan_id = row['remote_plan_id'] or row['plan_id']
            bucket[mode].add(plan_id)
        return {
            key: {mode: len(plan_ids) for mode, plan_ids in bucket.items()}
            for key, bucket in seen_by_mode.items()
        }

    def promoted_note_counts(self, *, delivery_mode=None):
        by_mode = self.promoted_note_counts_by_mode()
        if delivery_mode is None:
            return {
                key: total
                for key, counts in by_mode.items()
                if (total := sum(counts.values())) > 0
            }
        mode_key = normalize_remote_delivery_mode(delivery_mode) or '托管plus'
        return {
            key: cnt
            for key, counts in by_mode.items()
            if (cnt := counts.get(mode_key, 0)) > 0
        }

    def published_r2_product_ids(self):
        records = self.library.query(
            '''SELECT DISTINCT pn.product_id, b.package_snapshot
               FROM qianfan_ad_plan_notes pn
               JOIN qianfan_ad_plans p ON p.id = pn.plan_id
               JOIN qianfan_ad_batches b ON b.id = p.batch_id
               WHERE p.state = 'published' AND COALESCE(b.action_type, 'create') = 'create' '''
        )
        product_ids = set()
        for row in records:
            try:
                snap = json.loads(row['package_snapshot'] or '{}')
            except ValueError:
                snap = {}
            if normalize_remote_delivery_mode(snap.get('delivery_mode')) == R2_DELIVERY_MODE:
                product_ids.add(row['product_id'])
        return product_ids

    def published_plus_plan_counts(self):
        records = self.library.query(
            '''SELECT DISTINCT pn.product_id, pn.plan_id, b.package_snapshot
               FROM qianfan_ad_plan_notes pn
               JOIN qianfan_ad_plans p ON p.id = pn.plan_id
               JOIN qianfan_ad_batches b ON b.id = p.batch_id
               WHERE p.state = 'published' AND COALESCE(b.action_type, 'create') = 'create' '''
        )
        counts = {}
        for row in records:
            try:
                snap = json.loads(row['package_snapshot'] or '{}')
            except ValueError:
                snap = {}
            if snap.get('delivery_mode') == '托管plus':
                pid = row['product_id']
                counts[pid] = counts.get(pid, 0) + 1
        return counts

    def save_remote_plans(self, plans, *, synced_at=None, scope=SYNC_SCOPE_STANDARD):
        if scope not in SYNC_SCOPES:
            raise ValueError(f'不支持的同步范围：{scope}')
        target_modes = (R2_DELIVERY_MODE,) if scope == SYNC_SCOPE_R2 else ('托管plus', '托管')
        default_raw_mode = R2_DELIVERY_MODE if scope == SYNC_SCOPE_R2 else '托管plus'
        sync_key = R2_REMOTE_PLANS_SYNCED_AT_KEY if scope == SYNC_SCOPE_R2 else REMOTE_PLANS_SYNCED_AT_KEY
        placeholders = ','.join('?' for _ in target_modes)
        stamp = synced_at or now()
        cleaned = []
        seen_ids = set()
        for raw in plans or ():
            if not isinstance(raw, dict):
                continue
            rid = str(raw.get('remote_plan_id') or '').strip()
            mode = normalize_remote_delivery_mode(raw.get('delivery_mode') or default_raw_mode)
            if not REMOTE_PLAN_ID.fullmatch(rid) or rid in seen_ids or mode not in target_modes:
                continue
            seen_ids.add(rid)
            plan_name = _clean_plan_text(raw.get('plan_name') or '') or f'计划 {rid}'
            norm_pids = list(dict.fromkeys(
                str(p).strip() for p in (raw.get('product_ids') or ()) if NOTE_ID.fullmatch(str(p).strip())
            ))
            pid = str(raw.get('product_id') or '').strip()
            if NOTE_ID.fullmatch(pid):
                if pid not in norm_pids:
                    norm_pids.insert(0, pid)
            else:
                pid = norm_pids[0] if norm_pids else ''

            raw_pnotes = raw.get('product_notes')
            product_notes = {}
            if isinstance(raw_pnotes, dict):
                for raw_p, raw_nids in raw_pnotes.items():
                    p = str(raw_p).strip()
                    if not NOTE_ID.fullmatch(p):
                        continue
                    valid_nids = list(dict.fromkeys(
                        str(n).strip() for n in (raw_nids or ()) if NOTE_ID.fullmatch(str(n).strip())
                    ))
                    product_notes[p] = valid_nids
                    if p not in norm_pids:
                        norm_pids.append(p)
            if not pid and norm_pids:
                pid = norm_pids[0]

            note_ids = list(dict.fromkeys(
                str(n).strip()
                for n in (
                    *(raw.get('note_ids') or ()),
                    *(nid for nids in product_notes.values() for nid in nids),
                )
                if NOTE_ID.fullmatch(str(n).strip())
            ))
            if len(norm_pids) == 1 and norm_pids[0] not in product_notes and note_ids:
                product_notes[norm_pids[0]] = list(note_ids)

            try:
                reported_count = int(raw.get('note_count') or 0)
            except (TypeError, ValueError):
                reported_count = 0
            note_count = max(len(note_ids), max(0, reported_count))
            edit_url = sanitize_ad_edit_url(raw.get('edit_url'), rid, delivery_mode=mode)
            cleaned.append({
                'remote_plan_id': rid,
                'plan_name': plan_name,
                'product_id': pid,
                'product_ids': norm_pids,
                'product_notes': product_notes,
                'product_name': str(raw.get('product_name') or '').strip(),
                'delivery_mode': mode,
                'status': str(raw.get('status') or '').strip(),
                'note_ids': note_ids,
                'note_count': note_count,
                'edit_url': edit_url,
                'created_at': str(raw.get('created_at') or '').strip(),
                'raw': raw,
            })

        def save(c):
            c.execute('BEGIN IMMEDIATE')
            # Standard modes merge published rows in order. R2 keeps the latest product per key.
            single_product_fallback = scope == SYNC_SCOPE_R2
            local_by_remote_id = {}
            local_by_name = {}
            for row in c.execute(
                '''SELECT p.remote_plan_id, p.plan_name, p.items_json, b.package_snapshot
                   FROM qianfan_ad_plans p
                   JOIN qianfan_ad_batches b ON b.id = p.batch_id
                   WHERE p.state = 'published'
                   ORDER BY p.updated ASC, (COALESCE(b.action_type, 'create') = 'append_notes') ASC, p.rowid ASC'''
            ):
                rid_key = str(row[0] or '').strip()
                pname = _clean_plan_text(row[1] or '')
                try:
                    snapshot = json.loads(row[3] or '{}')
                    items = json.loads(row[2] or '[]')
                except ValueError:
                    continue
                mode = normalize_remote_delivery_mode(snapshot.get('delivery_mode')) if isinstance(snapshot, dict) else ''
                if mode not in target_modes:
                    continue
                item_pids = [
                    str(it.get('product_id') or '').strip()
                    for it in items
                    if NOTE_ID.fullmatch(str(it.get('product_id') or '').strip())
                ]
                if not item_pids:
                    continue
                for mapping, key in ((local_by_remote_id, rid_key), (local_by_name, pname)):
                    if not key:
                        continue
                    if single_product_fallback:
                        mapping[key] = item_pids[:1]
                        continue
                    bucket = mapping.setdefault(key, [])
                    for pid_item in item_pids:
                        if pid_item not in bucket:
                            bucket.append(pid_item)
            product_names = {
                row[0]: row[1]
                for row in c.execute('SELECT external_id, name FROM products')
                if row[0]
            }
            previous = {}
            for row in c.execute(
                f'''SELECT remote_plan_id, product_id, product_name, note_ids_json, note_count,
                           product_ids_json, product_notes_json
                    FROM qianfan_ad_remote_plans WHERE delivery_mode IN ({placeholders})''',
                target_modes,
            ):
                try:
                    prev_notes = [
                        str(n).strip() for n in json.loads(row[3] or '[]')
                        if NOTE_ID.fullmatch(str(n).strip())
                    ]
                except ValueError:
                    prev_notes = []
                try:
                    prev_pids = [
                        str(p).strip() for p in json.loads(row[5] or '[]')
                        if NOTE_ID.fullmatch(str(p).strip())
                    ]
                except ValueError:
                    prev_pids = []
                if not prev_pids and NOTE_ID.fullmatch(str(row[1] or '').strip()):
                    prev_pids = [str(row[1]).strip()]
                try:
                    raw_prev_pnotes = json.loads(row[6] or '{}')
                except ValueError:
                    raw_prev_pnotes = {}
                prev_pnotes = {
                    str(p).strip(): [
                        str(n).strip() for n in (nids or ()) if NOTE_ID.fullmatch(str(n).strip())
                    ]
                    for p, nids in (raw_prev_pnotes.items() if isinstance(raw_prev_pnotes, dict) else ())
                    if NOTE_ID.fullmatch(str(p).strip())
                }
                previous[row[0]] = (row[1] or '', row[2] or '', prev_notes, int(row[4] or 0), prev_pids, prev_pnotes)
            c.execute(f'DELETE FROM qianfan_ad_remote_plans WHERE delivery_mode IN ({placeholders})', target_modes)
            for plan in cleaned:
                prev = previous.get(plan['remote_plan_id'])
                use_prev = prev is not None and plan['raw'].get('detail_ok') is False
                name_matches = local_by_name.get(plan['plan_name'], ())
                id_matches = local_by_remote_id.get(plan['remote_plan_id'], ())
                if single_product_fallback:
                    fallback_pids = list(id_matches or name_matches)
                else:
                    fallback_pids = list(dict.fromkeys([*name_matches, *id_matches]))
                pids = (
                    list(plan['product_ids'])
                    or (list(prev[4]) if use_prev else [])
                    or fallback_pids
                )
                pid = plan['product_id'] or (prev[0] if use_prev else '') or (pids[0] if pids else '')
                if pid and pid not in pids:
                    pids.insert(0, pid)
                pname = (
                    plan['product_name']
                    or (prev[1] if use_prev else '')
                    or product_names.get(pid, '')
                )
                note_ids = plan['note_ids'] or (prev[2] if use_prev else [])
                product_notes = plan['product_notes'] or (prev[5] if use_prev else {})
                if not product_notes and len(pids) == 1 and note_ids:
                    product_notes = {pids[0]: list(note_ids)}
                note_count = (
                    plan['note_count']
                    if plan['note_ids'] or not use_prev
                    else max(len(note_ids), prev[3])
                )
                c.execute(
                    '''INSERT INTO qianfan_ad_remote_plans(
                           remote_plan_id, plan_name, product_id, product_name,
                           product_ids_json, product_notes_json,
                           delivery_mode, status, note_ids_json, note_count,
                           edit_url, created_at, raw_json, synced_at
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (
                        plan['remote_plan_id'],
                        plan['plan_name'],
                        pid,
                        pname,
                        encode(pids),
                        encode(product_notes),
                        plan['delivery_mode'],
                        plan['status'],
                        encode(note_ids),
                        note_count,
                        plan['edit_url'],
                        plan['created_at'],
                        encode(plan['raw']),
                        stamp,
                    ),
                )
            c.execute(
                'INSERT INTO app_meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                (sync_key, stamp),
            )
            return len(cleaned)

        return self.db.submit(save).result()

    def list_remote_plans(self, *, delivery_mode='托管plus'):
        if delivery_mode:
            records = self.library.query(
                '''SELECT r.*, COALESCE(NULLIF(r.product_name, ''), pr.name, '') AS resolved_product_name
                   FROM qianfan_ad_remote_plans r
                   LEFT JOIN products pr ON pr.external_id = r.product_id
                   WHERE r.delivery_mode = ?
                   ORDER BY (r.status != '有效'), r.created_at DESC, CAST(r.remote_plan_id AS INTEGER) DESC, r.remote_plan_id DESC''',
                (delivery_mode,),
            )
        else:
            records = self.library.query(
                '''SELECT r.*, COALESCE(NULLIF(r.product_name, ''), pr.name, '') AS resolved_product_name
                   FROM qianfan_ad_remote_plans r
                   LEFT JOIN products pr ON pr.external_id = r.product_id
                   ORDER BY (r.status != '有效'), r.created_at DESC, CAST(r.remote_plan_id AS INTEGER) DESC, r.remote_plan_id DESC'''
            )
        product_names_map = {
            row['external_id']: row['name']
            for row in self.library.query('SELECT external_id, name FROM products')
            if row.get('external_id')
        }
        for rec in records:
            rec['product_name'] = rec.pop('resolved_product_name', rec.get('product_name', ''))
            try:
                rec['note_ids'] = json.loads(rec.get('note_ids_json') or '[]')
            except ValueError:
                rec['note_ids'] = []
            try:
                pids = [
                    str(p).strip() for p in json.loads(rec.get('product_ids_json') or '[]')
                    if NOTE_ID.fullmatch(str(p).strip())
                ]
            except ValueError:
                pids = []
            if not pids and NOTE_ID.fullmatch(str(rec.get('product_id') or '').strip()):
                pids = [str(rec['product_id']).strip()]
            rec['product_ids'] = pids
            rec['product_count'] = len(pids)
            rec['product_names'] = {pid: product_names_map.get(pid, '') for pid in pids}
            try:
                pnotes = json.loads(rec.get('product_notes_json') or '{}')
            except ValueError:
                pnotes = {}
            if not isinstance(pnotes, dict):
                pnotes = {}
            if not pnotes and len(pids) == 1 and rec['note_ids']:
                pnotes = {pids[0]: list(rec['note_ids'])}
            rec['product_notes'] = pnotes
            try:
                rec['raw'] = json.loads(rec.get('raw_json') or '{}')
            except ValueError:
                rec['raw'] = {}
        return records

    def remote_plans_synced_at(self, *, scope=SYNC_SCOPE_STANDARD):
        sync_key = R2_REMOTE_PLANS_SYNCED_AT_KEY if scope == SYNC_SCOPE_R2 else REMOTE_PLANS_SYNCED_AT_KEY
        ts = self.db.get(sync_key, '')
        if ts:
            return ts
        target_modes = (R2_DELIVERY_MODE,) if scope == SYNC_SCOPE_R2 else ('托管plus', '托管')
        placeholders = ','.join('?' for _ in target_modes)
        rows_res = self.library.query(
            f'SELECT MAX(synced_at) AS ts FROM qianfan_ad_remote_plans WHERE delivery_mode IN ({placeholders})',
            target_modes,
        )
        return (rows_res[0]['ts'] or '') if rows_res else ''

    def mark_remote_plan_notes_appended(self, remote_plan_id, note_ids, *, items=None):
        rid = str(remote_plan_id or '').strip()
        item_list = []
        for it in items or ():
            if not isinstance(it, dict):
                continue
            pid = str(it.get('product_id') or '').strip()
            nids = [str(n).strip() for n in (it.get('note_ids') or ()) if NOTE_ID.fullmatch(str(n).strip())]
            if NOTE_ID.fullmatch(pid) and nids:
                item_list.append((pid, nids))
        valid_ids = list(dict.fromkeys([
            *[str(n).strip() for n in (note_ids or ()) if NOTE_ID.fullmatch(str(n).strip())],
            *[nid for _, nids in item_list for nid in nids],
        ]))
        if not rid or (not valid_ids and not item_list):
            return

        def update(c):
            row = c.execute(
                '''SELECT note_ids_json, note_count, product_id, product_ids_json, product_notes_json
                   FROM qianfan_ad_remote_plans WHERE remote_plan_id=?''',
                (rid,),
            ).fetchone()
            if not row:
                return
            try:
                existing = json.loads(row[0] or '[]')
            except ValueError:
                existing = []
            merged = list(dict.fromkeys([*existing, *valid_ids]))
            new_count = max(int(row[1] or 0), len(merged))

            primary_pid = str(row[2] or '').strip()
            try:
                existing_pids = [
                    str(p).strip() for p in json.loads(row[3] or '[]')
                    if NOTE_ID.fullmatch(str(p).strip())
                ]
            except ValueError:
                existing_pids = []
            if not existing_pids and NOTE_ID.fullmatch(primary_pid):
                existing_pids = [primary_pid]
            try:
                existing_pnotes = json.loads(row[4] or '{}')
            except ValueError:
                existing_pnotes = {}
            if not isinstance(existing_pnotes, dict):
                existing_pnotes = {}

            for pid, nids in item_list:
                if pid not in existing_pids:
                    existing_pids.append(pid)
                existing_pnotes[pid] = list(dict.fromkeys([*(existing_pnotes.get(pid) or []), *nids]))
            if not primary_pid and existing_pids:
                primary_pid = existing_pids[0]

            c.execute(
                '''UPDATE qianfan_ad_remote_plans
                   SET note_ids_json=?, note_count=?, product_id=?, product_ids_json=?, product_notes_json=?
                   WHERE remote_plan_id=?''',
                (encode(merged), new_count, primary_pid, encode(existing_pids), encode(existing_pnotes), rid),
            )

        self.db.submit(update).result()

    def ledger_entries(self, *, search='', product_id=None, account_name=None, only_unpromoted=False, delivery_mode=None):
        records = self.library.query(
            '''SELECT n.id AS note_id, n.title, n.account_name, n.published_at,
                      qp.product_id, COALESCE(pr.name, '') AS product_name
               FROM qianfan_notes n
               JOIN qianfan_products qp ON qp.note_id = n.id
               LEFT JOIN products pr ON pr.external_id = qp.product_id
               ORDER BY n.published_at DESC, n.id, qp.product_id'''
        )
        by_mode = self.promoted_note_counts_by_mode()
        mode_key = normalize_remote_delivery_mode(delivery_mode) if delivery_mode else ''
        terms = str(search or '').strip().casefold().split()
        result = []
        for row in records:
            counts_map = by_mode.get((row['product_id'], row['note_id']), {'托管plus': 0, '托管': 0, R2_DELIVERY_MODE: 0})
            row['promoted_by_mode'] = dict(counts_map)
            count = counts_map.get(mode_key, 0) if mode_key else sum(counts_map.values())
            row['promoted_count'] = count
            if only_unpromoted and count > 0:
                continue
            if product_id and row['product_id'] != product_id:
                continue
            if account_name and row['account_name'] != account_name:
                continue
            if terms:
                haystack = ' '.join(
                    str(row.get(k) or '')
                    for k in ('title', 'note_id', 'account_name', 'product_id', 'product_name', 'published_at')
                ).casefold()
                if not all(term in haystack for term in terms):
                    continue
            result.append(row)
        return result

    def create_batch(self, package_id, package_name, config, plans, *, execution_mode='auto_publish', _connection=None):
        if execution_mode not in EXECUTION_MODES:
            raise ValueError('无效的执行模式。')
        if not plans:
            raise ValueError('请至少勾选一条待搭建的推广计划。')
        validated = validate_package_config(config)
        bid_required = has_bid_input(validated)
        r2 = is_r2_mode(validated)
        cleaned_plans = []
        for idx, plan in enumerate(plans, 1):
            plan_name = sanitize_plan_name(plan.get('plan_name', ''))
            if not plan_name:
                raise ValueError(f'第 {idx} 条计划的名称不能为空。')
            if bid_required:
                bid_text = _positive_number_str(
                    plan.get('bid', ''),
                    f'第 {idx} 条计划的目标整体ROI' if r2 else f'第 {idx} 条计划的出价',
                    allow_empty=False,
                    max_decimals=2,
                    maximum=Decimal('100') if r2 else None,
                )
            else:
                bid_text = ''
            items = plan.get('items') or []
            if not items:
                raise ValueError(f'第 {idx} 条计划缺少商品。')
            if len(items) > MAX_PRODUCTS_BY_MODE[validated['delivery_mode']]:
                raise ValueError(f'第 {idx} 条计划的商品数量超出「{validated["delivery_mode"]}」上限。')
            normalized_items = []
            seen_products = set()
            total_notes = 0
            for item in items:
                pid = str(item.get('product_id') or '').strip()
                if not NOTE_ID.fullmatch(pid) or pid in seen_products:
                    raise ValueError(f'第 {idx} 条计划存在无效或重复的商品 ID。')
                seen_products.add(pid)
                note_ids = list(dict.fromkeys(str(n).strip() for n in (item.get('note_ids') or []) if str(n).strip()))
                if not note_ids or any(not NOTE_ID.fullmatch(n) for n in note_ids):
                    raise ValueError(f'第 {idx} 条计划的商品 {pid} 缺少有效关联笔记 ID。')
                total_notes += len(note_ids)
                normalized_items.append({
                    'product_id': pid,
                    'product_name': str(item.get('product_name') or '').strip(),
                    'note_ids': note_ids,
                })
            if total_notes > max_notes_for_mode(validated['delivery_mode']):
                raise ValueError(f"第 {idx} 条计划的笔记总数超过单次上限 {max_notes_for_mode(validated['delivery_mode'])}。")
            cleaned_plans.append({
                'position': idx,
                'plan_name': plan_name,
                'bid': bid_text,
                'items': normalized_items,
            })

        batch_id = uuid4().hex
        stamp = now()

        def save(c):
            if _connection is None:
                c.execute('BEGIN IMMEDIATE')
            pkg_ref = package_id if (
                package_id and c.execute('SELECT 1 FROM qianfan_ad_packages WHERE id=?', (package_id,)).fetchone()
            ) else None
            c.execute(
                '''INSERT INTO qianfan_ad_batches(id,package_id,package_name,package_snapshot,execution_mode,state,created,updated,action_type)
                   VALUES (?,?,?,?,?,?,?,?,?)''',
                (batch_id, pkg_ref, str(package_name or '').strip() or '未命名计划包', encode(validated),
                 execution_mode, 'ready', stamp, stamp, BATCH_ACTION_CREATE),
            )
            plan_ids = []
            for plan in cleaned_plans:
                plan_id = uuid4().hex
                plan_ids.append(plan_id)
                c.execute(
                    '''INSERT INTO qianfan_ad_plans(id,batch_id,position,plan_name,bid,items_json,state,message,evidence,created,updated,remote_plan_id)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (plan_id, batch_id, plan['position'], plan['plan_name'], plan['bid'],
                     encode(plan['items']), 'queued', '', '{}', stamp, stamp, ''),
                )
                for item in plan['items']:
                    c.executemany(
                        'INSERT OR IGNORE INTO qianfan_ad_plan_notes(plan_id,product_id,note_id) VALUES (?,?,?)',
                        [(plan_id, item['product_id'], nid) for nid in item['note_ids']],
                    )
            return batch_id, plan_ids

        return save(_connection) if _connection is not None else self.db.submit(save).result()

    def create_append_batch(self, package_id, package_name, config, tasks, *, execution_mode='auto_publish', _connection=None):
        if execution_mode not in EXECUTION_MODES:
            raise ValueError('无效的执行模式。')
        if not tasks:
            raise ValueError('请至少勾选一条待追加笔记的推广计划。')
        validated = validate_package_config(config)
        cleaned_tasks = []
        for idx, task in enumerate(tasks, 1):
            remote_plan_id = str(task.get('remote_plan_id') or '').strip()
            if not remote_plan_id:
                raise ValueError(f'第 {idx} 条任务缺少目标线上计划 ID。')
            if not REMOTE_PLAN_ID.fullmatch(remote_plan_id):
                raise ValueError(f'第 {idx} 条任务的目标线上计划 ID 无效。')
            plan_name = _clean_plan_text(task.get('plan_name') or '') or f'计划 {remote_plan_id}'
            items = task.get('items') or []
            if not items:
                raise ValueError(f'第 {idx} 条追加任务缺少商品。')
            if len(items) > MAX_PRODUCTS_BY_MODE[validated['delivery_mode']]:
                raise ValueError(
                    f'第 {idx} 条追加任务的商品数量超出「{validated["delivery_mode"]}」上限 {MAX_PRODUCTS_BY_MODE[validated["delivery_mode"]]}。'
                )
            normalized_items = []
            seen_products = set()
            total_notes = 0
            for item in items:
                pid = str(item.get('product_id') or '').strip()
                if not NOTE_ID.fullmatch(pid) or pid in seen_products:
                    raise ValueError(f'第 {idx} 条追加任务存在无效或重复的商品 ID。')
                seen_products.add(pid)
                note_ids = list(dict.fromkeys(str(n).strip() for n in (item.get('note_ids') or []) if str(n).strip()))
                if not note_ids or any(not NOTE_ID.fullmatch(n) for n in note_ids):
                    raise ValueError(f'第 {idx} 条追加任务的商品 {pid} 缺少有效待加笔记 ID。')
                total_notes += len(note_ids)
                normalized_items.append({
                    'product_id': pid,
                    'product_name': str(item.get('product_name') or '').strip(),
                    'note_ids': note_ids,
                })
            if total_notes > max_notes_for_mode(validated['delivery_mode']):
                raise ValueError(
                    f"第 {idx} 条追加任务的笔记总数超过单次上限 {max_notes_for_mode(validated['delivery_mode'])}。"
                )
            edit_url = sanitize_ad_edit_url(
                task.get('edit_url'),
                remote_plan_id,
                delivery_mode=validated['delivery_mode'],
            )
            cleaned_tasks.append({
                'position': idx,
                'remote_plan_id': remote_plan_id,
                'plan_name': plan_name,
                'edit_url': edit_url,
                'items': normalized_items,
            })

        batch_id = uuid4().hex
        stamp = now()

        def save(c):
            if _connection is None:
                c.execute('BEGIN IMMEDIATE')
            pkg_ref = package_id if (
                package_id and c.execute('SELECT 1 FROM qianfan_ad_packages WHERE id=?', (package_id,)).fetchone()
            ) else None
            c.execute(
                '''INSERT INTO qianfan_ad_batches(id,package_id,package_name,package_snapshot,execution_mode,state,created,updated,action_type)
                   VALUES (?,?,?,?,?,?,?,?,?)''',
                (batch_id, pkg_ref, str(package_name or '').strip() or '未命名计划包', encode(validated),
                 execution_mode, 'ready', stamp, stamp, BATCH_ACTION_APPEND),
            )
            plan_ids = []
            for task in cleaned_tasks:
                plan_id = uuid4().hex
                plan_ids.append(plan_id)
                c.execute(
                    '''INSERT INTO qianfan_ad_plans(id,batch_id,position,plan_name,bid,items_json,state,message,evidence,created,updated,remote_plan_id)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (plan_id, batch_id, task['position'], task['plan_name'], '',
                     encode(task['items']), 'queued', '', encode({'edit_url': task['edit_url']}),
                     stamp, stamp, task['remote_plan_id']),
                )
                for item in task['items']:
                    c.executemany(
                        'INSERT OR IGNORE INTO qianfan_ad_plan_notes(plan_id,product_id,note_id) VALUES (?,?,?)',
                        [(plan_id, item['product_id'], nid) for nid in item['note_ids']],
                    )
            return batch_id, plan_ids

        return save(_connection) if _connection is not None else self.db.submit(save).result()

    def create_smart_batches(self, package_id, package_name, config, append_tasks, create_tasks, *, execution_mode):
        """Save both history batches in one transaction before dispatching either."""
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            args = (package_id, package_name, config)
            options = {'execution_mode': execution_mode, '_connection': c}
            return [
                method(*args, tasks, **options)
                for method, tasks in ((self.create_append_batch, append_tasks), (self.create_batch, create_tasks))
                if tasks
            ]

        return self.db.submit(save).result()

    def list_batches(self, limit=30):
        batches = self.library.query(
            '''SELECT b.*,
                      (SELECT COUNT(*) FROM qianfan_ad_plans p WHERE p.batch_id=b.id) AS total_count,
                      (SELECT COUNT(*) FROM qianfan_ad_plans p WHERE p.batch_id=b.id AND p.state='published') AS published_count,
                      (SELECT COUNT(*) FROM qianfan_ad_plans p WHERE p.batch_id=b.id AND p.state='filled') AS filled_count,
                      (SELECT COUNT(*) FROM qianfan_ad_plans p WHERE p.batch_id=b.id AND p.state IN ('failed','uncertain')) AS failed_count
               FROM qianfan_ad_batches b
               ORDER BY b.created DESC LIMIT ?''',
            (limit,),
        )
        for batch in batches:
            batch['package_snapshot'] = json.loads(batch['package_snapshot'])
            batch['action_type'] = batch.get('action_type') or BATCH_ACTION_CREATE
        return batches

    def batch_plans(self, batch_id):
        plans = self.library.query(
            'SELECT * FROM qianfan_ad_plans WHERE batch_id=? ORDER BY position',
            (batch_id,),
        )
        for plan in plans:
            plan['items'] = json.loads(plan['items_json'])
            plan['evidence'] = json.loads(plan['evidence'] or '{}')
        return plans

    def get_plan(self, plan_id):
        found = self.library.query('SELECT * FROM qianfan_ad_plans WHERE id=?', (plan_id,))
        if not found:
            return None
        plan = found[0]
        plan['items'] = json.loads(plan['items_json'])
        plan['evidence'] = json.loads(plan['evidence'] or '{}')
        return plan

    def mark_plan_running(self, plan_id):
        stamp = now()

        def update(c):
            row = c.execute('SELECT batch_id FROM qianfan_ad_plans WHERE id=?', (plan_id,)).fetchone()
            if not row:
                raise ValueError('找不到推广计划记录。')
            c.execute("UPDATE qianfan_ad_plans SET state='running', message='正在 Edge 搭建…', updated=? WHERE id=?", (stamp, plan_id))
            c.execute("UPDATE qianfan_ad_batches SET state='running', updated=? WHERE id=?", (stamp, row[0]))

        self.db.submit(update).result()

    def record_plan_result(self, plan_id, state, *, message='', evidence=None):
        if state not in PLAN_STATES:
            raise ValueError(f'无效计划状态：{state}')
        stamp = now()
        evidence = evidence if isinstance(evidence, dict) else {}
        encoded_evidence = encode(evidence)
        remote_id = str(evidence.get('remote_plan_id') or '').strip()
        if state != 'published' or not REMOTE_PLAN_ID.fullmatch(remote_id):
            remote_id = ''
        missing_pairs = extract_missing_note_pairs(evidence) if state == 'published' else set()

        def update(c):
            row = c.execute('SELECT batch_id FROM qianfan_ad_plans WHERE id=?', (plan_id,)).fetchone()
            if not row:
                return
            c.execute(
                '''UPDATE qianfan_ad_plans SET state=?, message=?, evidence=?, updated=?,
                   remote_plan_id=COALESCE(NULLIF(remote_plan_id, ''), ?) WHERE id=?''',
                (state, str(message or ''), encoded_evidence, stamp, remote_id, plan_id),
            )
            if missing_pairs:
                c.executemany(
                    'DELETE FROM qianfan_ad_plan_notes WHERE plan_id=? AND product_id=? AND note_id=?',
                    [(plan_id, pid, nid) for pid, nid in missing_pairs],
                )
            remaining = c.execute(
                "SELECT COUNT(*) FROM qianfan_ad_plans WHERE batch_id=? AND state IN ('queued','running')",
                (row[0],),
            ).fetchone()[0]
            if remaining == 0:
                c.execute("UPDATE qianfan_ad_batches SET state='completed', updated=? WHERE id=? AND state!='cancelled'", (stamp, row[0]))
            else:
                c.execute('UPDATE qianfan_ad_batches SET updated=? WHERE id=?', (stamp, row[0]))

        self.db.submit(update).result()

    def reset_plan_for_retry(self, plan_id):
        stamp = now()

        def update(c):
            row = c.execute('SELECT batch_id FROM qianfan_ad_plans WHERE id=?', (plan_id,)).fetchone()
            if not row:
                raise ValueError('找不到推广计划记录。')
            c.execute("UPDATE qianfan_ad_plans SET state='queued', message='', updated=? WHERE id=?", (stamp, plan_id))
            c.execute("UPDATE qianfan_ad_batches SET state='ready', updated=? WHERE id=?", (stamp, row[0]))

        self.db.submit(update).result()

    def cancel_batch(self, batch_id):
        stamp = now()

        def update(c):
            result = c.execute("UPDATE qianfan_ad_plans SET state='cancelled', message='已停止', updated=? WHERE batch_id=? AND state='queued'", (stamp, batch_id))
            if result.rowcount:
                c.execute("UPDATE qianfan_ad_batches SET state='cancelled', updated=? WHERE id=? AND state!='completed'", (stamp, batch_id))

        self.db.submit(update).result()

    def recover_interrupted(self):
        """Transition leftover running plans/batches from a previous crash into safe uncertain/paused states."""
        stamp = now()
        reason = '程序上次异常退出，计划状态未确认，请在千帆推广管理核实后再决定是否重跑。'

        def recover(c):
            cur = c.execute(
                "UPDATE qianfan_ad_plans SET state='uncertain', message=?, updated=? WHERE state='running'",
                (reason, stamp),
            )
            recovered = cur.rowcount or 0
            running_batches = c.execute(
                "SELECT id FROM qianfan_ad_batches WHERE state='running'"
            ).fetchall()
            for (batch_id,) in running_batches:
                remaining_queued = c.execute(
                    "SELECT COUNT(*) FROM qianfan_ad_plans WHERE batch_id=? AND state='queued'",
                    (batch_id,),
                ).fetchone()[0]
                next_state = 'paused' if remaining_queued > 0 else 'completed'
                c.execute(
                    'UPDATE qianfan_ad_batches SET state=?, updated=? WHERE id=?',
                    (next_state, stamp, batch_id),
                )
            return recovered

        return self.db.submit(recover).result()
