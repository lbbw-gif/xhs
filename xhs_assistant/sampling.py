"""Independent reference selection, retaining exact version identities."""
import json
import random
from pathlib import Path
from .topics import clean_body
from .field_sampling import allowed


def prefer_unused(pool, previous_id=None, recent_notes=None):
    """Order shuffled candidates: outside recent window -> oldest in window -> exact previous."""
    items = list(pool)
    random.shuffle(items)
    rank = {}
    for index, note_id in enumerate(recent_notes or ()):
        if note_id and note_id not in rank:
            rank[note_id] = index

    def priority(record):
        if previous_id is not None and record['id'] == previous_id:
            return (2, 0)
        if record['note_id'] in rank:
            return (1, -rank[record['note_id']])
        return (0, 0)

    items.sort(key=priority)
    return items


def choose_sources(references, fields, previous=None, recent=None):
    previous = previous if isinstance(previous,dict) else {}
    recent = recent if isinstance(recent,dict) else {}
    pools = {}
    for field in fields:
        pool=[r for r in references if allowed(r,field) and
              ((json.loads(r['images']) and all(Path(p).is_file() for p in r.get('paths',[])))
               if field=='images' else clean_body(r[field]) if field=='body' else r[field].strip())]
        pools[field]=prefer_unused(pool, previous.get(field), recent.get(field))
    def solve(index, used, chosen):
        if index==len(fields):return chosen
        field=fields[index]
        for r in pools[field]:
            if r['note_id'] in used:continue
            found=solve(index+1,used|{r['note_id']},{**chosen,field:r})
            if found is not None:return found
        return None
    result=solve(0,set(),{})
    if result is None:raise ValueError('当前赛道没有足够的不同来源，请补充参考笔记，或单独更换一项。')
    return result
