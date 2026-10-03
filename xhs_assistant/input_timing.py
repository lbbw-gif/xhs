"""Per-note input rate, shared within the current data directory."""
import json
import random
DEFAULT_RANGE = (200, 300)
KEY = 'publication_input_cpm_range'


def validate(value):
    if (not isinstance(value, (list,tuple)) or len(value)!=2
        or any(type(v) is not int or not 1<=v<=3000 for v in value)
        or value[0]>value[1]):
        raise ValueError('请输入 1～3000 字/分钟，最低不能高于最高。')
    return tuple(value)


def load(library):
    raw=library.db.get(KEY)
    if not raw:return DEFAULT_RANGE
    try:return validate(json.loads(raw))
    except (ValueError,TypeError):raise ValueError('已保存的输入速度范围无效，请到通用设置重新设置。')


def save(library,value):
    library.db.set(KEY,json.dumps(validate(value)))


def sample(bounds):
    return random.randint(*validate(bounds))
