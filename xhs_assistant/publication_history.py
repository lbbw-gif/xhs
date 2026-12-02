"""Queryable note/product associations from immutable publication snapshots."""
import json
from .storage import write_json
from .library import now

STATES={'succeeded':'已发布','uncertain':'待核实','failed':'发布失败'}

STATUS_SQL = """CASE WHEN EXISTS(SELECT 1 FROM publication_records r WHERE r.draft_id=d.id AND r.state='uncertain')
 THEN '待核实' WHEN EXISTS(SELECT 1 FROM publication_records r WHERE r.draft_id=d.id AND r.state='succeeded')
 THEN '已发布' ELSE '未发布' END"""


def object_json(value):
    try:
        result=json.loads(value or '{}')
        return result if isinstance(result,dict) else {}
    except (ValueError,TypeError):return {}


class PublicationHistory:
    def __init__(self,library):self.library=library

    def list(self,track,query='',state='succeeded',include_simulated=False):
        if not track:return []
        if state not in (*STATES,''):raise ValueError('未知发布状态。')
        records=self.library.query('''SELECT r.*,a.snapshot FROM publication_records r
            JOIN drafts d ON d.id=r.draft_id LEFT JOIN browser_fill_attempts a ON a.id=r.id
            WHERE d.track_id=? ORDER BY r.created DESC,r.id DESC''',(track,))
        terms=query.strip().casefold().split();result=[]
        for record in records:
            if state and record['state']!=state:continue
            snapshot=object_json(record['snapshot']);evidence=object_json(record['evidence'])
            if evidence.get('source') == '千帆':
                snapshot = evidence['snapshot'] | {'account': evidence}
            account=snapshot.get('account') or {};product=snapshot.get('product') or {};copy=snapshot.get('copy') or {}
            simulated=bool(account.get('simulation') or evidence.get('simulation'))
            if simulated and not include_simulated:continue
            row={'record_id':record['id'],'draft_id':record['draft_id'],'track_id':track,
                 'submitted_at':evidence.get('published_at', record['created']),'state':record['state'],'status':STATES[record['state']],
                 'note_id':str(evidence.get('note_id') or ''),'title':str(copy.get('title') or ''),
                 'product_id':str(product.get('external_id') or ''),'product_name':str(product.get('name') or ''),
                 'account_id':str(account.get('account_id') or ''),'account_name':str(account.get('account_name') or ''),
                 'window':str(account.get('sequence') or ''),'profile_id':str(account.get('profile_id') or ''),'url':str(evidence.get('url') or ''),
                 'message':str(evidence.get('message') or evidence.get('basis') or ''),'simulation':simulated,
                 'association_complete':bool(evidence.get('note_id') and product.get('external_id'))}
            haystack=' '.join(str(v) for v in row.values()).casefold()
            if (snapshot.get('publication_mode')=='manual_no_product'
                    or snapshot.get('publication_options',{}).get('bind_product') is False):
                row['product_id']='';row['product_name']='不挂商品';row['association_complete']=False
                haystack=' '.join(str(v) for v in row.values()).casefold()
            if all(term in haystack for term in terms):result.append(row)
        return result

    @staticmethod
    def export(path,records):
        write_json(path,{'format':'xhs-publication-records','version':1,'exported_at':now(),
                         'count':len(records),'records':[{k:v for k,v in row.items() if k not in ('note_id','url','association_complete')} for row in records]})
