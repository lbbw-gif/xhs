"""Independent reference selection, retaining exact version identities."""
import json
import random
from pathlib import Path
from .topics import clean_body
from .field_sampling import allowed


def choose_sources(references, fields, previous=None):
    previous = previous if isinstance(previous,dict) else {}
    pools = {}
    for field in fields:
        pool=[r for r in references if allowed(r,field) and
              ((json.loads(r['images']) and all(Path(p).is_file() for p in r.get('paths',[])))
               if field=='images' else clean_body(r[field]) if field=='body' else r[field].strip())]
        random.shuffle(pool)
        pool.sort(key=lambda r:r['id']==previous.get(field))
        pools[field]=pool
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
