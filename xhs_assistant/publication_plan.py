"""A persistent selection, not a publisher. Only real receipts establish publication."""
from .library import rows, now


STATUS_SQL = """CASE WHEN EXISTS(SELECT 1 FROM publication_records r WHERE r.draft_id=d.id AND r.state='uncertain')
 THEN '待核实' WHEN EXISTS(SELECT 1 FROM publication_records r WHERE r.draft_id=d.id AND r.state='succeeded')
 THEN '已发布' ELSE '未发布' END"""


class PublicationPlan:
    def __init__(self, library): self.library = library

    def add(self, track, keys, confirmed_repeats=()):
        if not keys: raise ValueError('请先勾选任务。')
        def save(c):
            c.execute('BEGIN IMMEDIATE')
            found = []
            for key in set(keys):
                records = rows(c, f'SELECT d.id,{STATUS_SQL} AS status FROM drafts d WHERE d.id=? AND d.track_id=?', (key, track))
                if not records: raise ValueError('任务范围已变化，请重新勾选。')
                record = records[0]
                if record['status'] == '待核实': raise ValueError('存在发布结果待核实的任务，请先确认结果，避免重复发布。')
                if record['status'] == '已发布' and key not in confirmed_repeats:
                    raise ValueError('包含已发布任务，需要明确确认再次加入。')
                found.append(key)
            for key in found: c.execute('INSERT OR IGNORE INTO publication_queue VALUES (?,?)', (key, now()))
            return len(found)
        return self.library.db.submit(save).result()

    def remove(self, track, keys):
        keys = list(keys)
        def save(c):
            from .publication_plans import assert_unreserved
            c.execute('BEGIN IMMEDIATE')
            for key in keys:
                assert_unreserved(c, key)
            for key in keys:
                c.execute('DELETE FROM publication_queue WHERE draft_id=? AND EXISTS(SELECT 1 FROM drafts WHERE id=? AND track_id=?)', (key,key,track))
        self.library.db.submit(save).result()
