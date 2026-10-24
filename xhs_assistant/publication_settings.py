"""New operator preferences; never reads or migrates old engine settings."""
from pathlib import Path
import json
from .storage import write_json

SETTINGS_FILE = 'caopanshou-publish-settings.json'


def validate_options(options):
    if not isinstance(options, dict) or set(options) != {'bind_product'} or type(options['bind_product']) is not bool:
        raise ValueError('绑定商品设置无效，请重新保存发布设置。')
    return {'bind_product': options['bind_product']}


def load_config(root):
    path = Path(root) / SETTINGS_FILE
    if not path.exists():
        return {'bind_product': True, 'after_publish_window': 'keep', 'browser_layout': 'tile'}
    return validate_config(json.loads(path.read_text(encoding='utf-8')))


def validate_config(config):
    if not isinstance(config, dict) or set(config) - {'bind_product', 'after_publish_window', 'browser_layout'}:
        raise ValueError('发布设置无效，请重新保存。')
    options = validate_options({'bind_product': config.get('bind_product')})
    action = config.get('after_publish_window', 'keep')
    if action not in ('keep', 'minimize'):
        raise ValueError('请选择最小化窗口或保持窗口原样。')
    layout = config.get('browser_layout', 'tile')
    if layout not in ('tile', 'keep'):
        raise ValueError('请选择自动平铺或保持当前位置。')
    return {**options, 'after_publish_window': action, 'browser_layout': layout}


def save_config(root, options):
    config = validate_config(options)
    missing = {'after_publish_window', 'browser_layout'} - set(options)
    if missing:
        previous = load_config(root)
        for key in missing:
            config[key] = previous[key]
    write_json(Path(root) / SETTINGS_FILE, config)


def freeze_options(root, snapshot, *, options=None):
    config = load_config(root) if options is None else validate_config(options)
    options = {'bind_product': config['bind_product']}
    # Read compatibility only: keep existing manual-entry data isolated. No new edition.
    if snapshot.get('publication_mode') == 'manual_no_product':
        options['bind_product'] = False
    return options
