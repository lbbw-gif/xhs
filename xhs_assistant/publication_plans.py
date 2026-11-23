"""Persistent publication planning. No scheduler, browser connection, or UI side effects."""
import json
from uuid import uuid4

from .library import encode, now, rows
from .review import Review
from .publication_contracts import content_snapshot
from .publication_settings import freeze_options, load_config


TERMINAL = ('completed', 'cancelled')


def install(c):
    statements = [
        """CREATE TABLE publication_plans (
            id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(id),
            state TEXT NOT NULL CHECK(state IN ('ready','running','paused','completed','cancelled')),
            revision INTEGER NOT NULL CHECK(revision>0), started INTEGER NOT NULL CHECK(started IN (0,1)),
            simulation INTEGER NOT NULL CHECK(simulation IN (0,1)),
            gap_min INTEGER NOT NULL CHECK(gap_min>=0), gap_max INTEGER NOT NULL CHECK(gap_max>=gap_min AND gap_max<=1440),
            cursor INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, updated TEXT NOT NULL)""",
        "CREATE UNIQUE INDEX publication_plan_current ON publication_plans(track_id) WHERE state NOT IN ('completed','cancelled')",
        """CREATE TABLE publication_plan_windows (
            plan_id TEXT NOT NULL REFERENCES publication_plans(id), sequence INTEGER NOT NULL CHECK(sequence>0),
            position INTEGER NOT NULL CHECK(position>=0), quantity INTEGER NOT NULL CHECK(quantity>=0),
            profile_id TEXT NOT NULL DEFAULT '', held_reason TEXT NOT NULL DEFAULT '',
            next_due TEXT NOT NULL DEFAULT '', drawn_gap INTEGER,
            PRIMARY KEY(plan_id,sequence), UNIQUE(plan_id,position))""",
        """CREATE TABLE publication_plan_items (
            id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES publication_plans(id),
            draft_id TEXT NOT NULL REFERENCES drafts(id), sequence INTEGER NOT NULL,
            position INTEGER NOT NULL CHECK(position>=0), snapshot TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','failed','uncertain','stale','cancelled')),
            attempt_id TEXT UNIQUE REFERENCES browser_fill_attempts(id), message TEXT NOT NULL DEFAULT '',
            UNIQUE(plan_id,draft_id), UNIQUE(id,draft_id),
            FOREIGN KEY(plan_id,sequence) REFERENCES publication_plan_windows(plan_id,sequence))""",
        """CREATE TABLE publication_reservations (
            draft_id TEXT PRIMARY KEY REFERENCES drafts(id), item_id TEXT NOT NULL UNIQUE,
            FOREIGN KEY(item_id,draft_id) REFERENCES publication_plan_items(id,draft_id))""",
        """CREATE TABLE publication_draft_targets (
            draft_id TEXT PRIMARY KEY REFERENCES drafts(id), sequence INTEGER NOT NULL CHECK(sequence>0),
            profile_id TEXT NOT NULL, simulation INTEGER NOT NULL CHECK(simulation IN (0,1)), created TEXT NOT NULL)""",
        """CREATE TABLE publication_item_images (
            item_id TEXT NOT NULL REFERENCES publication_plan_items(id),
            version_id TEXT NOT NULL REFERENCES image_versions(id), asset_id TEXT NOT NULL REFERENCES assets(id),
            PRIMARY KEY(item_id,version_id))""",
        """CREATE TABLE publication_execution_owner (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), plan_id TEXT NOT NULL UNIQUE REFERENCES publication_plans(id))""",
    ]
    for sql in statements:
        c.execute(sql.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ').replace('CREATE UNIQUE INDEX ', 'CREATE UNIQUE INDEX IF NOT EXISTS '))


def assert_unreserved(c, key):
    if c.execute('SELECT 1 FROM publication_reservations WHERE draft_id=?', (key,)).fetchone():
        raise ValueError('成稿已被发布计划占用，请先在计划中移除或结束计划。')


def remove_task_history(c, draft, *, detach_idle=False):
    for item in rows(c, '''SELECT i.id,i.plan_id,i.sequence,p.state,i.state AS item_state
            FROM publication_plan_items i JOIN publication_plans p ON p.id=i.plan_id
            WHERE i.draft_id=?''', (draft,)):
        if detach_idle:
            if (item['state'] == 'running' or item['item_state'] == 'running' or c.execute(
                    'SELECT 1 FROM publication_execution_owner WHERE plan_id=?', (item['plan_id'],)).fetchone()):
                raise ValueError('关联发布计划正在执行，请等它结束或暂停后再删除。')
        elif item['state'] not in TERMINAL or item['item_state'] in ('running', 'uncertain'):
            raise ValueError('任务被未结束的发布计划引用，不能删除。请先结束计划。')
        plan, sequence = item['plan_id'], item['sequence']
        if detach_idle:
            c.execute('DELETE FROM publication_reservations WHERE item_id=?', (item['id'],))
        c.execute('DELETE FROM publication_item_images WHERE item_id=?', (item['id'],))
        c.execute('DELETE FROM publication_plan_items WHERE id=?', (item['id'],))
        if not c.execute('SELECT 1 FROM publication_plan_items WHERE plan_id=?', (plan,)).fetchone():
            c.execute('DELETE FROM publication_plan_windows WHERE plan_id=?', (plan,))
            c.execute('DELETE FROM publication_plans WHERE id=?', (plan,))
            continue
        siblings = c.execute('''SELECT id FROM publication_plan_items WHERE plan_id=? AND sequence=?
                               ORDER BY position,id''', (plan,sequence)).fetchall()
        c.executemany('UPDATE publication_plan_items SET position=? WHERE id=?',
                      [(position, sibling[0]) for position, sibling in enumerate(siblings)])
        c.execute('UPDATE publication_plan_windows SET quantity=? WHERE plan_id=? AND sequence=?',
                  (len(siblings),plan,sequence))
        c.execute('UPDATE publication_plans SET revision=revision+1,updated=? WHERE id=?', (now(),plan))
        if detach_idle and item['state'] == 'paused':
            _settle(c, plan)
    c.execute('DELETE FROM publication_draft_targets WHERE draft_id=?', (draft,))


def assert_execution_allowed(c, key, account, item_id=None):
    """Called inside the original prepare transaction, including legacy entry points."""
    from .publication_state import FillError
    reserved = c.execute('SELECT item_id FROM publication_reservations WHERE draft_id=?', (key,)).fetchone()
    owner = c.execute('SELECT plan_id FROM publication_execution_owner').fetchone()
    if item_id is None:
        if reserved or owner:
            raise FillError('成稿被发布计划占用或已有计划运行，请在发布计划中操作。')
    else:
        item = c.execute('SELECT plan_id,sequence,state FROM publication_plan_items WHERE id=? AND draft_id=?', (item_id,key)).fetchone()
        if not reserved or reserved[0] != item_id or not item or not owner or owner[0] != item[0] or item[2] != 'queued':
            raise FillError('发布计划占用或执行状态已变化。')
        if account.get('sequence') != item[1]:
            raise FillError('执行窗口与计划分配不一致。')
    target = c.execute('SELECT sequence,profile_id,simulation FROM publication_draft_targets WHERE draft_id=?', (key,)).fetchone()
    identity = (account.get('sequence'), account.get('profile_id'), int(bool(account.get('simulation'))))
    if target and tuple(target) != identity:
        raise FillError('这篇成稿已固定发布窗口，不能更换窗口或环境。')
    if item_id is not None and not target:
        c.execute('INSERT INTO publication_draft_targets VALUES (?,?,?,?,?)', (key,*identity,now()))


def _settle(c, plan_id, *, keep_running=False):
    """Reconcile from durable evidence, never from translated UI messages."""
    plan = c.execute('SELECT state,started FROM publication_plans WHERE id=?',(plan_id,)).fetchone()
    if not plan or not plan[1]:
        return
    changed = False
    for item in rows(c, 'SELECT * FROM publication_plan_items WHERE plan_id=? AND attempt_id IS NOT NULL', (plan_id,)):
        record = c.execute('SELECT state FROM publication_records WHERE id=?', (item['attempt_id'],)).fetchone()
        attempt = c.execute('SELECT state FROM browser_fill_attempts WHERE id=?', (item['attempt_id'],)).fetchone()
        if attempt and attempt[0] == 'running':
            continue
        if record:
            state = record[0]
        elif item['state'] in ('running','queued'):
            state = 'stale' if attempt and attempt[0] == 'stale' else 'failed'
        else:
            continue
        if state != item['state']:
            c.execute('UPDATE publication_plan_items SET state=? WHERE id=?', (state,item['id']))
            if item['state'] in ('queued','running'):
                from .publication_cooldown import sync_plan, persist, utcnow
                if not sync_plan(c, item['attempt_id']):
                    raw=c.execute('SELECT snapshot FROM browser_fill_attempts WHERE id=?',(item['attempt_id'],)).fetchone()
                    if raw:
                        persist(c,item['attempt_id'],utcnow())
            changed = True
    if keep_running and plan[0]=='running':
        if changed:c.execute('UPDATE publication_plans SET revision=revision+1,updated=? WHERE id=?',(now(),plan_id))
        return
    pending = c.execute("SELECT 1 FROM publication_plan_items WHERE plan_id=? AND state IN ('queued','running','uncertain')", (plan_id,)).fetchone()
    running = c.execute("SELECT 1 FROM publication_plan_items WHERE plan_id=? AND state='running'", (plan_id,)).fetchone()
    if running:
        return
    next_state = 'paused' if pending else 'completed'
    if plan[0] in TERMINAL:
        next_state = plan[0]
    if changed or plan[0] != next_state:
        c.execute('UPDATE publication_plans SET state=?,revision=revision+1,updated=? WHERE id=?',
                  (next_state,now(),plan_id))
    c.execute('DELETE FROM publication_execution_owner WHERE plan_id=?', (plan_id,))
    if not pending:
        c.execute('DELETE FROM publication_reservations WHERE item_id IN (SELECT id FROM publication_plan_items WHERE plan_id=?)', (plan_id,))


def recover(c):
    for (key,) in c.execute("SELECT id FROM publication_plans WHERE started=1 AND state NOT IN ('completed','cancelled')").fetchall():
        _settle(c, key)


class PublicationPlans:
    def __init__(self, library):
        self.library, self.db = library, library.db

    @staticmethod
    def _plan(c, track, key, revision=None, editable=False):
        found = rows(c, 'SELECT * FROM publication_plans WHERE id=? AND track_id=?', (key,track))
        if not found:
            raise ValueError('发布计划不存在或不属于当前赛道。')
        p = found[0]
        if revision is not None and p['revision'] != revision:
            raise ValueError('发布计划已变化，请刷新后重试。')
        if editable and (p['started'] or p['state'] != 'ready'):
            raise ValueError('计划已开始或结束，不能修改分配。')
        return p

    @staticmethod
    def _window(c, track, sequence):
        owners = [r[0] for r in c.execute('SELECT track_id FROM track_browser_bindings WHERE sequence=?', (sequence,))]
        if owners != [track]:
            raise ValueError('窗口未绑定当前赛道或存在跨赛道归属冲突，请先整理窗口绑定。')

    def _snapshot(self, c, track, key, plan_id=None):
        if c.execute("SELECT 1 FROM publication_records WHERE draft_id=? AND state='succeeded'", (key,)).fetchone():
            raise ValueError('已发布，不能重复加入计划。可在发布记录中查看。')
        if c.execute("SELECT 1 FROM publication_records WHERE draft_id=? AND state='uncertain'", (key,)).fetchone():
            raise ValueError('发布结果待核实，暂不能加入计划。请先在发布记录中核实。')
        if c.execute("SELECT 1 FROM browser_fill_attempts WHERE draft_id=? AND state='running'", (key,)).fetchone():
            raise ValueError('成稿正在执行，不能加入计划。')
        reservation = c.execute('SELECT i.plan_id FROM publication_reservations r JOIN publication_plan_items i ON i.id=r.item_id WHERE r.draft_id=?', (key,)).fetchone()
        if reservation and reservation[0] != plan_id:
            raise ValueError('成稿已被其他发布计划占用。')
        if c.execute("SELECT 1 FROM image_jobs WHERE draft_id=? AND state IN ('queued','running')", (key,)).fetchone():
            raise ValueError('成稿图片仍在处理。')
        snapshot = Review._snapshot(c,track,key)
        from .content_audits import require
        require(c,key,self.library.root,clean=True)
        approved = c.execute('SELECT snapshot FROM reviews WHERE draft_id=? AND valid=1', (key,)).fetchone()
        if not approved or json.loads(approved[0]) != snapshot:
            raise ValueError('当前成稿尚未确认或已变化。')
        errors = Review(self.library).errors(snapshot)
        if errors:
            raise ValueError('\n'.join(errors))
        return snapshot

    def candidates(self, track, *, plan_id=None):
        def query(c):
            result = []
            for d in rows(c, """SELECT d.id FROM drafts d WHERE d.track_id=?
                    AND NOT EXISTS (SELECT 1 FROM publication_records r
                                    WHERE r.draft_id=d.id AND r.state='succeeded')
                    ORDER BY d.created,d.id""", (track,)):
                key = d['id']
                row = c.execute('SELECT title FROM copy_drafts WHERE draft_id=?', (key,)).fetchone()
                item = dict(draft_id=key, title=row[0] if row else '', eligible=False,
                            in_queue=bool(c.execute('SELECT 1 FROM publication_queue WHERE draft_id=?', (key,)).fetchone()))
                try:
                    item['snapshot'] = self._snapshot(c,track,key,plan_id)
                    item['eligible'] = True; item['reason'] = ''
                except ValueError as exc:
                    item['reason'] = str(exc)
                result.append(item)
            return result
        return self.db.submit(query).result()

    def preferences(self, track):
        raw=self.db.get('publication_preferences:'+track)
        return json.loads(raw) if raw else {}

    def save_preferences(self, track, quantities, gap_min, gap_max, uniform=1):
        quantities=dict(quantities)
        if any(type(k) is not int or k<=0 or type(v) is not int or not 0<=v<=100 for k,v in quantities.items()):
            raise ValueError('请选择窗口并填写有效目标篇数。')
        if type(gap_min) is not int or type(gap_max) is not int or not 0<=gap_min<=gap_max<=1440:
            raise ValueError('间隔须为 0–1440 分钟整数，最小值不能大于最大值。')
        if type(uniform) is not int or not 1<=uniform<=100:raise ValueError('统一篇数须为 1–100 的整数。')
        def write(c):
            for sequence in quantities:self._window(c,track,sequence)
            c.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)',
                      ('publication_preferences:'+track,encode(dict(quantities=quantities,gap_min=gap_min,gap_max=gap_max,uniform=uniform))))
        self.db.submit(write).result()

    def preview(self, track, keys, quantities, gap_min, gap_max, *, plan_id=None):
        keys = list(keys); quantities = dict(quantities)
        if not keys or len(set(keys)) != len(keys):
            raise ValueError('请选择不重复的成稿。')
        if not quantities or any(type(k) is not int or k<=0 or type(v) is not int or not 0<=v<=100 for k,v in quantities.items()) or not sum(quantities.values()):
            raise ValueError('请选择窗口并填写 0–100 的整数篇数，至少一个窗口有稿。')
        if type(gap_min) is not int or type(gap_max) is not int or not 0<=gap_min<=gap_max<=1440:
            raise ValueError('间隔须为 0–1440 分钟整数，最小值不能大于最大值。')
        selected_count=len(keys)
        keys=keys[:sum(quantities.values())]
        def query(c):
            if plan_id:
                self._plan(c,track,plan_id,editable=True)
            for sequence in quantities:
                self._window(c,track,sequence)
            snapshots = {key:self._snapshot(c,track,key,plan_id) for key in keys}
            options = {'bind_product': load_config(self.library.root)['bind_product']}
            for snapshot in snapshots.values():
                snapshot['publication_options'] = freeze_options(self.library.root, snapshot, options=options)
            slots = {sequence:0 for sequence in sorted(quantities)}; items=[]
            while len(items)<min(len(keys),sum(quantities.values())):
                for sequence in slots:
                    if slots[sequence]<quantities[sequence] and len(items)<len(keys):
                        key=keys[len(items)]
                        target=c.execute('SELECT sequence FROM publication_draft_targets WHERE draft_id=?',(key,)).fetchone()
                        if target and target[0]!=sequence:
                            raise ValueError('成稿已有固定发布窗口，请按原窗口安排。')
                        items.append(dict(draft_id=key,sequence=sequence,position=slots[sequence],snapshot=snapshots[key]))
                        slots[sequence]+=1
            return dict(track_id=track,plan_id=plan_id,keys=keys,quantities=quantities,
                        gap_min=gap_min,gap_max=gap_max,items=items,required=sum(quantities.values()),
                        selected=selected_count,shortage=max(0,sum(quantities.values())-len(keys)),
                        surplus=max(0,selected_count-sum(quantities.values())),suggested_quantities=slots)
        return self.db.submit(query).result()

    def save(self, preview, *, revision=None, simulation=False, layout=None):
        value=json.loads(json.dumps(preview)); quantities={int(k):v for k,v in value['quantities'].items()}
        fresh=self.preview(value['track_id'],value['keys'],quantities,value['gap_min'],value['gap_max'],plan_id=value['plan_id'])
        if fresh['shortage'] or fresh['surplus']:
            raise ValueError('选稿与目标篇数不一致，请补选、减少或确认缩减后重新预览。')
        if fresh['items']!=value['items']:
            raise ValueError('预览成稿已变化，请重新预览。')
        if layout is not None:
            layout=list(layout)
            source={i['draft_id']:i for i in fresh['items']}
            if not layout or len({key for key,_ in layout})!=len(layout) or any(key not in source or type(seq) is not int or seq<=0 for key,seq in layout):
                raise ValueError('分配必须包含不重复的本批成稿及有效窗口。')
            quantities={seq:0 for seq in quantities}
            arranged=[]
            for draft,seq in layout:
                position=quantities.get(seq,0)
                arranged.append({**source[draft],'sequence':seq,'position':position})
                quantities[seq]=position+1
            fresh['items']=arranged
        def write(c):
            c.execute('BEGIN IMMEDIATE'); track=value['track_id']; key=value['plan_id']
            if key:
                p=self._plan(c,track,key,revision,editable=True)
                if revision is None:
                    raise ValueError('修改计划必须提供版本。')
                if p['simulation']!=bool(simulation):
                    raise ValueError('不能改变计划的模拟模式。')
            elif c.execute("SELECT 1 FROM publication_plans WHERE track_id=? AND state NOT IN ('completed','cancelled')",(track,)).fetchone():
                raise ValueError('该赛道已有未结束计划，请编辑原计划或先结束。')
            for item in fresh['items']:
                self._window(c,track,item['sequence'])
                if self._snapshot(c,track,item['draft_id'],key)!=content_snapshot(item['snapshot']):
                    raise ValueError('成稿已变化，请重新预览。')
                target=c.execute('SELECT sequence FROM publication_draft_targets WHERE draft_id=?',(item['draft_id'],)).fetchone()
                if target and target[0]!=item['sequence']:
                    raise ValueError('成稿目标窗口已固定。')
            if key:
                c.execute('DELETE FROM publication_reservations WHERE item_id IN (SELECT id FROM publication_plan_items WHERE plan_id=?)',(key,))
                c.execute('DELETE FROM publication_item_images WHERE item_id IN (SELECT id FROM publication_plan_items WHERE plan_id=?)',(key,))
                c.execute('DELETE FROM publication_plan_items WHERE plan_id=?',(key,));c.execute('DELETE FROM publication_plan_windows WHERE plan_id=?',(key,))
                c.execute('UPDATE publication_plans SET revision=revision+1,gap_min=?,gap_max=?,updated=? WHERE id=?',(value['gap_min'],value['gap_max'],now(),key))
            else:
                key=uuid4().hex
                c.execute('INSERT INTO publication_plans VALUES (?,?,?,?,?,?,?,?,?,?,?)',(key,track,'ready',1,0,int(bool(simulation)),value['gap_min'],value['gap_max'],0,now(),now()))
            for position,(sequence,quantity) in enumerate(sorted(quantities.items())):
                c.execute('INSERT INTO publication_plan_windows(plan_id,sequence,position,quantity) VALUES (?,?,?,?)',(key,sequence,position,quantity))
            for item in fresh['items']:
                identity=uuid4().hex; draft=item['draft_id']
                c.execute('INSERT INTO publication_plan_items(id,plan_id,draft_id,sequence,position,snapshot,state) VALUES (?,?,?,?,?,?,?)',
                          (identity,key,draft,item['sequence'],item['position'],encode(item['snapshot']),'queued'))
                c.execute('INSERT INTO publication_reservations VALUES (?,?)',(draft,identity))
                c.executemany('INSERT INTO publication_item_images VALUES (?,?,?)',[(identity,img['version_id'],img['asset_id']) for img in item['snapshot']['images']])
                c.execute('INSERT OR IGNORE INTO publication_queue VALUES (?,?)',(draft,now()))
            return key
        return self.db.submit(write).result()

    def get(self, track, key):
        def query(c):
            p=self._plan(c,track,key)
            p['windows']=rows(c,'SELECT * FROM publication_plan_windows WHERE plan_id=? ORDER BY position',(key,))
            p['items']=rows(c,'SELECT * FROM publication_plan_items WHERE plan_id=? ORDER BY sequence,position,id',(key,))
            for item in p['items']:item['snapshot']=json.loads(item['snapshot'])
            return p
        return self.db.submit(query).result()

    def list(self, track):
        return self.library.query('SELECT * FROM publication_plans WHERE track_id=? ORDER BY created DESC,id',(track,))

    def edit_items(self, track, key, revision, assignments):
        """Ordered (item_id, window_sequence) pairs. Omitting an item removes it."""
        assignments=list(assignments)
        if any(type(sequence) is not int or sequence<=0 for _,sequence in assignments):
            raise ValueError('窗口序号必须是正整数。')
        if len({i for i,_ in assignments})!=len(assignments):raise ValueError('不能重复分配同一篇。')
        def write(c):
            c.execute('BEGIN IMMEDIATE');self._plan(c,track,key,revision,editable=True)
            current={i['id']:i for i in rows(c,'SELECT * FROM publication_plan_items WHERE plan_id=?',(key,))}
            counts={r[0]:0 for r in c.execute('SELECT sequence FROM publication_plan_windows WHERE plan_id=?',(key,))}
            for identity,sequence in assignments:
                if identity not in current:raise ValueError('计划项不属于当前计划。')
                self._window(c,track,sequence)
                target=c.execute('SELECT sequence FROM publication_draft_targets WHERE draft_id=?',(current[identity]['draft_id'],)).fetchone()
                if target and target[0]!=sequence:raise ValueError('成稿目标窗口已固定。')
                if sequence not in counts:
                    c.execute('INSERT INTO publication_plan_windows(plan_id,sequence,position,quantity) VALUES (?,?,?,0)',(key,sequence,len(counts)))
                    counts[sequence]=0
                c.execute('UPDATE publication_plan_items SET sequence=?,position=? WHERE id=?',(sequence,counts[sequence],identity));counts[sequence]+=1
            for identity in set(current)-{i for i,_ in assignments}:
                c.execute('DELETE FROM publication_reservations WHERE item_id=?',(identity,))
                c.execute('DELETE FROM publication_item_images WHERE item_id=?',(identity,))
                c.execute('DELETE FROM publication_plan_items WHERE id=?',(identity,))
            for sequence,quantity in counts.items():
                c.execute('UPDATE publication_plan_windows SET quantity=? WHERE plan_id=? AND sequence=?',(quantity,key,sequence))
            c.execute('UPDATE publication_plans SET revision=revision+1,updated=? WHERE id=?',(now(),key))
        self.db.submit(write).result()

    def cancel(self, track, key, revision):
        def write(c):
            c.execute('BEGIN IMMEDIATE');p=self._plan(c,track,key,revision)
            if p['state'] in TERMINAL:raise ValueError('计划已结束。')
            if c.execute("SELECT 1 FROM publication_plan_items i JOIN browser_fill_attempts a ON a.id=i.attempt_id WHERE i.plan_id=? AND a.state='running'",(key,)).fetchone():
                raise ValueError('当前篇仍在执行，请等待结束后取消。')
            _settle(c,key)
            c.execute("UPDATE publication_plan_items SET state='cancelled' WHERE plan_id=? AND state='queued'",(key,))
            c.execute("UPDATE publication_plans SET state='cancelled',revision=revision+1,updated=? WHERE id=?",(now(),key))
            c.execute('DELETE FROM publication_reservations WHERE item_id IN (SELECT id FROM publication_plan_items WHERE plan_id=?)',(key,))
            c.execute('DELETE FROM publication_execution_owner WHERE plan_id=?',(key,))
        self.db.submit(write).result()

    def prepare_simulated_item(self, track, key, revision, item_id, account):
        """Phase-one transaction seam. Real plan execution is deliberately unavailable."""
        from .workbench_publication import WorkbenchPublication
        if account.get('simulation') is not True or account.get('identity_mode')!='window' or not account.get('profile_id'):
            raise ValueError('第一批只支持隔离模拟准备，不支持真实计划执行。')
        service=WorkbenchPublication(self.library)
        def write(c):
            c.execute('BEGIN IMMEDIATE');p=self._plan(c,track,key,revision)
            if not p['simulation'] or p['state'] not in ('ready','paused'):raise ValueError('计划模式或状态不允许模拟准备。')
            found=rows(c,'SELECT * FROM publication_plan_items WHERE id=? AND plan_id=?',(item_id,key))
            if not found or found[0]['state']!='queued':raise ValueError('计划项不属于当前计划或已执行。')
            item=found[0];self._window(c,track,item['sequence'])
            window=c.execute('SELECT profile_id FROM publication_plan_windows WHERE plan_id=? AND sequence=?',(key,item['sequence'])).fetchone()
            if window[0] and window[0]!=account['profile_id']:
                raise ValueError('窗口环境 ID 已变化，请先核实原目标。')
            if self._snapshot(c,track,item['draft_id'],key)!=content_snapshot(json.loads(item['snapshot'])):raise ValueError('成稿已变化，不能执行旧计划。')
            if c.execute('SELECT 1 FROM publication_execution_owner').fetchone():raise ValueError('已有发布计划执行中。')
            c.execute('INSERT INTO publication_execution_owner VALUES (1,?)',(key,))
            c.execute("UPDATE publication_plans SET state='running',started=1,revision=revision+1,updated=? WHERE id=?",(now(),key))
            attempt=service._prepare(c,track,item['draft_id'],account,plan_item_id=item_id)
            c.execute("UPDATE publication_plan_items SET state='running',attempt_id=? WHERE id=?",(attempt['id'],item_id))
            c.execute('UPDATE publication_plan_windows SET profile_id=? WHERE plan_id=? AND sequence=?',(account['profile_id'],key,item['sequence']))
            return attempt
        return self.db.submit(write).result()

    def reconcile(self, track, key):
        def write(c):
            c.execute('BEGIN IMMEDIATE');self._plan(c,track,key);_settle(c,key)
        self.db.submit(write).result()


def validate_integrity(c):
    """Used by full backup and restore; snapshots may legitimately be stale."""
    for p in rows(c,'SELECT * FROM publication_plans'):
        items=rows(c,'SELECT * FROM publication_plan_items WHERE plan_id=?',(p['id'],))
        for item in items:
            snap=json.loads(item['snapshot'])
            draft=c.execute('SELECT track_id,product_id FROM drafts WHERE id=?',(item['draft_id'],)).fetchone()
            if not draft or snap['draft_id']!=item['draft_id'] or snap['track_id']!=p['track_id'] or tuple(draft)!=(p['track_id'],snap['product']['id']):
                raise ValueError('发布计划快照与成稿、商品或赛道不一致。')
            images={(r[0],r[1]) for r in c.execute('SELECT version_id,asset_id FROM publication_item_images WHERE item_id=?',(item['id'],))}
            if images!={(i['version_id'],i['asset_id']) for i in snap['images']}:raise ValueError('发布计划图片引用缺失。')
            for img in snap['images']:
                found=c.execute('''SELECT a.path,a.sha256 FROM image_versions v JOIN assets a ON a.id=v.asset_id
                    JOIN image_slots s ON s.id=v.slot_id WHERE v.id=? AND a.id=? AND s.id=? AND s.draft_id=?''',
                    (img['version_id'],img['asset_id'],img['slot_id'],item['draft_id'])).fetchone()
                if not found or tuple(found)!=(img['path'],img['sha256']):raise ValueError('发布计划图片快照不一致。')
            reserved=c.execute('SELECT item_id FROM publication_reservations WHERE draft_id=?',(item['draft_id'],)).fetchone()
            if p['state'] not in TERMINAL and (not reserved or reserved[0]!=item['id']):raise ValueError('发布计划占用缺失。')
            if p['state'] in TERMINAL and reserved and reserved[0]==item['id']:raise ValueError('已结束计划仍占用成稿。')
            if item['attempt_id']:
                attempt=c.execute('SELECT draft_id,snapshot FROM browser_fill_attempts WHERE id=?',(item['attempt_id'],)).fetchone()
                if not attempt or attempt[0]!=item['draft_id']:raise ValueError('发布计划执行关联不一致。')
                account=json.loads(attempt[1])['account']
                if account.get('sequence')!=item['sequence'] or bool(account.get('simulation'))!=bool(p['simulation']):raise ValueError('发布计划执行窗口或模式不一致。')
                target=c.execute('SELECT sequence,profile_id,simulation FROM publication_draft_targets WHERE draft_id=?',(item['draft_id'],)).fetchone()
                if not target or tuple(target)!=(item['sequence'],account.get('profile_id'),int(p['simulation'])):raise ValueError('发布计划固定目标不一致。')
        for w in rows(c,'SELECT * FROM publication_plan_windows WHERE plan_id=?',(p['id'],)):
            siblings=[i for i in items if i['sequence']==w['sequence']]
            if len(siblings)!=w['quantity'] or sorted(i['position'] for i in siblings)!=list(range(len(siblings))):raise ValueError('发布计划篇数或顺序不一致。')
