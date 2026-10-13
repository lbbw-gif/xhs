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
        return {'bind_product': True}
    return validate_options(json.loads(path.read_text(encoding='utf-8')))


def save_config(root, options):
    write_json(Path(root) / SETTINGS_FILE, validate_options(options))


def freeze_options(root, snapshot, *, options=None):
    options = load_config(root) if options is None else validate_options(options)
    # Read compatibility only: keep existing manual-entry data isolated. No new edition.
    if snapshot.get('publication_mode') == 'manual_no_product':
        options['bind_product'] = False
    return options
