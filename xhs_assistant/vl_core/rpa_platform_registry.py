"""Platform metadata and aggregation reconstructed from original lines 19-250."""
from .rpa_status_types import (RPA_STATUS_CANCELLED, RPA_STATUS_ERROR, RPA_STATUS_PARTIAL,
    RPA_STATUS_PUBLISHED, RPA_STATUS_PUBLISHING, RPA_STATUS_UNPUBLISHED, RPA_STATUS_UNSUPPORTED)

PLATFORM_XHS = 'xhs'
PLATFORM_DOUYIN = 'douyin'
SUPPORTED_PLATFORMS = (PLATFORM_XHS,)
PLATFORM_NAMES = {'xhs': '小红书', 'douyin': '抖音'}
PLATFORM_ENTITLEMENTS = {'xhs': 'publish:xhs', 'douyin': 'publish:douyin'}
PLATFORM_CODE_ALIASES = {'xhs': {'xiaohongshu', 'xiao_hong_shu', 'xhs'}, 'douyin': {'douyin'}}
PLATFORM_ABBREVIATIONS = {'xhs': '红', 'douyin': '抖'}
PLATFORM_NAME_TO_ID = {name: platform_id for platform_id, name in PLATFORM_NAMES.items()}
PLATFORM_STATUS_COLUMNS = {'xhs': ('小红书状态', '小红书备注'), 'douyin': ('抖音状态', '抖音备注')}
PLATFORM_PUBLISH_URLS = {'xhs': 'https://creator.xiaohongshu.com/publish/publish',
                         'douyin': 'https://creator.douyin.com/creator-micro/content/upload'}
PLATFORM_TASK_COLUMNS = ['发布平台', '当前平台', '小红书状态', '小红书备注', '抖音状态', '抖音备注']


def normalize_platform_ids(platforms):
    if platforms is None:
        return []
    if isinstance(platforms, str):
        raw_items = [item.strip() for item in platforms.replace('，', ',').split(',')]
    else:
        raw_items = [str(item).strip() for item in platforms]
    selected = set()
    for item in raw_items:
        platform_id = item if item in PLATFORM_NAMES else PLATFORM_NAME_TO_ID.get(item, '')
        if platform_id:
            selected.add(platform_id)
    return [platform_id for platform_id in SUPPORTED_PLATFORMS if platform_id in selected]


def serialize_platforms(platforms):
    return ','.join(PLATFORM_NAMES[item] for item in normalize_platform_ids(platforms))


def _platform_id_from_backend_code(platform_code):
    value = str(platform_code or '').strip().lower()
    for platform_id, aliases in PLATFORM_CODE_ALIASES.items():
        if value in aliases:
            return platform_id
    return ''


def _platform_id_from_entitlement_detail(item):
    platform_id = _platform_id_from_backend_code(item.get('platform_code'))
    if platform_id:
        return platform_id
    entitlement_code = str(item.get('entitlement_code') or '').strip().lower()
    if ':' in entitlement_code:
        return _platform_id_from_backend_code(entitlement_code.rsplit(':', 1)[-1])
    return ''


def platforms_from_entitlements(entitlements, entitlement_details=None):
    values = {str(item).strip().lower() for item in (entitlements or [])}
    selected = set()
    for item in entitlement_details or []:
        if not isinstance(item, dict):
            continue
        entitlement_code = str(item.get('entitlement_code') or '').strip().lower()
        if entitlement_code not in values:
            continue
        platform_id = _platform_id_from_entitlement_detail(item)
        if platform_id:
            selected.add(platform_id)
    for platform_id in SUPPORTED_PLATFORMS:
        if PLATFORM_ENTITLEMENTS[platform_id] in values:
            selected.add(platform_id)
    return [platform_id for platform_id in SUPPORTED_PLATFORMS if platform_id in selected]


def unauthorized_platforms(platforms, allowed_platforms):
    allowed = set(normalize_platform_ids(allowed_platforms))
    return [platform_id for platform_id in normalize_platform_ids(platforms) if platform_id not in allowed]


def ensure_platforms_authorized(platforms, allowed_platforms):
    denied = unauthorized_platforms(platforms, allowed_platforms)
    if denied:
        names = '、'.join(PLATFORM_NAMES[item] for item in denied)
        raise PermissionError(f'当前授权未包含以下发布平台：{names}，请先使用平台加购码')
    return normalize_platform_ids(platforms)


def platform_summary(platforms, arrow=True):
    values = [PLATFORM_ABBREVIATIONS[item] for item in normalize_platform_ids(platforms)]
    return ('→' if arrow else '').join(values) or '未配置'


def platform_status_column(platform_id):
    return PLATFORM_STATUS_COLUMNS[platform_id][0]


def platform_remark_column(platform_id):
    return PLATFORM_STATUS_COLUMNS[platform_id][1]


def get_platform_publish_url(platform_id):
    try:
        return PLATFORM_PUBLISH_URLS[platform_id]
    except KeyError as exc:
        raise ValueError(f'未配置平台发布页面: {platform_id}') from exc


def get_task_start_publish_url(task):
    for platform_id in get_task_platforms(task):
        status = str(task.get(platform_status_column(platform_id), '') or '').strip()
        if status != RPA_STATUS_PUBLISHED:
            return get_platform_publish_url(platform_id)
    return ''


def get_task_platforms(task):
    return normalize_platform_ids(task.get('发布平台'))


def build_platform_task_fields(platforms):
    platform_ids = normalize_platform_ids(platforms)
    fields = {'发布平台': serialize_platforms(platform_ids), '当前平台': ''}
    for status_col, remark_col in PLATFORM_STATUS_COLUMNS.values():
        fields[status_col] = ''
        fields[remark_col] = ''
    return fields


def platform_status_summary(task):
    status_symbols = {RPA_STATUS_PUBLISHED: '✓', RPA_STATUS_PUBLISHING: '…',
        RPA_STATUS_ERROR: '×', RPA_STATUS_CANCELLED: '×', RPA_STATUS_UNSUPPORTED: '×'}
    parts = []
    for platform_id in get_task_platforms(task):
        status = str(task.get(platform_status_column(platform_id), '') or '').strip()
        parts.append(f"{PLATFORM_ABBREVIATIONS[platform_id]}{status_symbols.get(status, '-')}")
    return ' '.join(parts) or '未配置'


def aggregate_platform_status(task):
    platform_ids = get_task_platforms(task)
    if not platform_ids:
        return RPA_STATUS_ERROR, '未配置发布平台'
    entries = []
    for platform_id in platform_ids:
        status_col, remark_col = PLATFORM_STATUS_COLUMNS[platform_id]
        status = str(task.get(status_col, '') or '').strip() or RPA_STATUS_UNPUBLISHED
        remark = str(task.get(remark_col, '') or '').strip()
        entries.append((platform_id, status, remark))
    statuses = [item[1] for item in entries]
    if RPA_STATUS_PUBLISHING in statuses:
        overall = RPA_STATUS_PUBLISHING
    elif all(status == RPA_STATUS_PUBLISHED for status in statuses):
        overall = RPA_STATUS_PUBLISHED
    elif any(status == RPA_STATUS_PUBLISHED for status in statuses):
        overall = RPA_STATUS_PARTIAL
    elif all(status in {'', RPA_STATUS_UNPUBLISHED} for status in statuses):
        overall = RPA_STATUS_UNPUBLISHED
    elif RPA_STATUS_CANCELLED in statuses:
        overall = RPA_STATUS_CANCELLED
    else:
        overall = RPA_STATUS_ERROR
    remark_parts = []
    for platform_id, status, remark in entries:
        if status in {RPA_STATUS_ERROR, RPA_STATUS_CANCELLED, RPA_STATUS_UNSUPPORTED}:
            text = remark or status
            remark_parts.append(f'{PLATFORM_NAMES[platform_id]}：{text}')
    return overall, '；'.join(remark_parts)


def apply_aggregate_platform_status(task):
    status, remark = aggregate_platform_status(task)
    task['状态'] = status
    task['备注'] = remark
    return status, remark


def get_platform_publisher_class(platform_id):
    if platform_id != 'xhs':
        raise ValueError('仅支持小红书图文')
    from .rpa_platform_xhs import XhsRpa
    return XhsRpa
