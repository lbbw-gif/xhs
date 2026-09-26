"""Committed operation history, shared by services and the log viewer."""
import re


def safe_text(value):
    text = str(value or '')
    text = re.sub(r'(?i)(authorization|cookie|set-cookie)\s*[:=][^\r\n]*', r'\1: [已隐藏]', text)
    text = re.sub(r'(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|token)(["\s]*[:=]["\s]*)([^\s,;}]+)', r'\1\2[已隐藏]', text)
    text = re.sub(r'\bsk-[A-Za-z0-9_-]+', '[已隐藏]', text)
    text = re.sub(r'https?://[^\s]+', '[接口地址已隐藏]', text)
    return text[:1500]


def install(conn):
    conn.execute('''CREATE TABLE operation_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL,
        source TEXT NOT NULL, task_id TEXT NOT NULL DEFAULT '',
        level TEXT NOT NULL, stage TEXT NOT NULL, message TEXT NOT NULL)''')
    conn.execute('CREATE INDEX operation_task ON operation_events(task_id,created,id)')
    conn.execute('CREATE INDEX operation_time ON operation_events(created,id)')
    # Triggers commit/roll back with the state changes. Repeated checkpoints are ignored.
    for table, source, detail in [('browser_fill_attempts','浏览器填写','message'),
                                  ('copy_jobs','AI 文案','error'), ('image_jobs','图片处理','message')]:
        stage = "NEW.stage" if table == 'browser_fill_attempts' else "NEW.state"
        changed = 'NEW.state != OLD.state'
        if table == 'browser_fill_attempts': changed += ' OR NEW.stage != OLD.stage'
        changed += f' OR NEW.{detail} != OLD.{detail}'
        values = f"""strftime('%Y-%m-%dT%H:%M:%fZ','now'),'{source}',NEW.draft_id,
            CASE WHEN NEW.state='failed' THEN '错误'
                 WHEN NEW.state IN ('interrupted','stale','cancelled','uncertain') THEN '提醒' ELSE '信息' END,
            log_safe({stage}),log_safe(NEW.{detail})"""
        for action, condition in [('INSERT',''),('UPDATE','WHEN '+changed)]:
            conn.execute(f'''CREATE TRIGGER operation_{table}_{action} AFTER {action} ON {table}
                {condition} BEGIN INSERT INTO operation_events(created,source,task_id,level,stage,message)
                VALUES ({values}); END''')
        # Existing records are identified as snapshots, never fabricated step-by-step history.
        conn.execute(f'''INSERT INTO operation_events(created,source,task_id,level,stage,message)
            SELECT strftime('%Y-%m-%dT%H:%M:%fZ',updated),'{source}',draft_id,
            CASE WHEN state='failed' THEN '错误' WHEN state IN ('interrupted','stale','cancelled') THEN '提醒' ELSE '信息' END,
            '历史状态：' || state,log_safe({detail}) FROM {table}''')
    for table, task, source, stage, message in [
        ('copy_history','NEW.draft_id','文案保存','已保存',"'文案版本 ' || NEW.revision || ' · ' || NEW.reason"),
        ('draft_revisions','NEW.draft_id','图文制作','已保存',"'图片版本 ' || NEW.revision || ' · ' || NEW.reason"),
        ('drafts','NEW.id','图文制作','已创建',"'制作任务已创建'"),
        ('publication_queue','NEW.draft_id','任务清单','已加入',"'加入本次清单，不代表发布'"),
        ('products',"''",'资料管理','商品已保存',"'商品 ID：' || NEW.external_id"),
        ('note_versions',"''",'资料管理','参考笔记已保存',"'参考笔记版本已入库'"),
    ]:
        actions = ['INSERT','UPDATE'] if table == 'products' else ['INSERT']
        for action in actions:
            conn.execute(f'''CREATE TRIGGER operation_{table}_{action} AFTER {action} ON {table}
                BEGIN INSERT INTO operation_events(created,source,task_id,level,stage,message)
                VALUES(strftime('%Y-%m-%dT%H:%M:%fZ','now'),'{source}',{task},'信息','{stage}',log_safe({message})); END''')
    conn.execute('''CREATE TRIGGER operation_queue_delete AFTER DELETE ON publication_queue BEGIN
        INSERT INTO operation_events(created,source,task_id,level,stage,message)
        VALUES(strftime('%Y-%m-%dT%H:%M:%fZ','now'),'任务清单',OLD.draft_id,'信息','已移出','任务内容保留'); END''')


class OperationLog:
    def __init__(self, db): self.db = db

    def record(self, source, stage, message='', task_id='', level='信息'):
        return self.db.submit(lambda c: c.execute('''INSERT INTO operation_events
            (created,source,task_id,level,stage,message) VALUES(strftime('%Y-%m-%dT%H:%M:%fZ','now'),?,?,?,?,?)''',
            (safe_text(source),task_id,level,safe_text(stage),safe_text(message))).lastrowid)

    def read(self, task='', level='', source='', before=None, limit=300):
        def query(c):
            clauses=[]; args=[]
            for column,value in [('task_id',task),('level',level),('source',source)]:
                if value: clauses.append(f'e.{column}=?'); args.append(value)
            if before is not None:
                clauses.append('(e.created,e.id) < (SELECT created,id FROM operation_events WHERE id=?)'); args.append(before)
            where=' WHERE '+' AND '.join(clauses) if clauses else ''
            cursor=c.execute('''SELECT e.*, COALESCE(cd.title,'') AS title FROM operation_events e
                LEFT JOIN copy_drafts cd ON cd.draft_id=e.task_id''' + where + ' ORDER BY e.created DESC,e.id DESC LIMIT ?',(*args,limit))
            keys=[d[0] for d in cursor.description]
            return [dict(zip(keys,row)) for row in cursor.fetchall()]
        return self.db.submit(query)


STATE_NAMES={'queued':'等待处理','running':'处理中','succeeded':'已完成','failed':'未完成',
             'interrupted':'已中断','cancelled':'已取消','stale':'内容已变化','filled':'已填写（未发布）'}


def stage_name(value):
    if value.startswith('历史状态：'): return '历史状态：'+STATE_NAMES.get(value[5:],value[5:])
    return STATE_NAMES.get(value,value)


def format_rows(rows):
    return '\n'.join(' | '.join(str(row.get(k,'')) for k in ('created','level','source','task_id'))
                     +' | '+stage_name(row['stage'])+' | '+safe_text(row['message']) for row in rows)
