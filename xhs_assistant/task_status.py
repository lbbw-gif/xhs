"""Exclusive task categories, independent of publication queue membership."""
from .title_policy import count_title

TASK_FILTERS = (
    ('制作中', '制作中'),
    ('待分发', '待发布'),
    ('已分发', '已分发'),
    ('已发布', '已发布'),
    ('待核实', '待核实'),
    ('全部', 'all'),
)
TASK_LABELS = {value: label for label, value in TASK_FILTERS}


PROGRESS_COLUMNS = """
 (SELECT cd.body FROM copy_drafts cd WHERE cd.draft_id=d.id) AS copy_body,
 (EXISTS(SELECT 1 FROM content_confirmations cc WHERE cc.draft_id=d.id AND cc.copy_revision IS NOT NULL)
  OR EXISTS(SELECT 1 FROM codex_batches b JOIN codex_copy_candidates a ON a.batch_id=b.id
            WHERE b.draft_id=d.id AND b.active=1)) AS copy_review_started,
 EXISTS(SELECT 1 FROM copy_drafts cd JOIN content_confirmations cc ON cc.draft_id=cd.draft_id
   WHERE cd.draft_id=d.id AND cc.copy_revision=cd.revision) AS copy_confirmed,
 EXISTS(SELECT 1 FROM content_confirmations cc WHERE cc.draft_id=d.id AND cc.image_revision=d.revision) AS images_confirmed,
 (SELECT count(*) FROM image_slots s WHERE s.draft_id=d.id AND s.active=1 AND EXISTS(
   SELECT 1 FROM image_jobs j WHERE j.slot_id=s.id AND j.output_version=s.adopted_version_id AND j.state='succeeded')) AS processed_count
"""


def decorate(record):
    published = record['publication_status']
    reviewed = record['review_state'] == '可用成稿'
    valid_copy = bool((record.get('copy_title') or '').strip() and
                      (record.get('copy_body') or '').strip() and count_title(record.get('copy_title') or '') <= 20)
    total = record['image_count']
    if published in ('待核实', '已发布'):
        category = published
    else:
        category = '待发布' if reviewed and valid_copy and record['copy_confirmed'] and record['images_confirmed'] and total and record['processed_count'] == total else '制作中'
        if category == '待发布' and record.get('mobile_dispatched'):
            category = '已分发'
    if category != '制作中':
        pending = {'待发布':'成稿已确认', '已分发':'已写入手机同步目录，等待发布确认',
                   '已发布':'发布成功已记录', '待核实':'请核实发布结果'}[category]
    elif not valid_copy or not record['copy_confirmed']:
        pending = '待确认文案' if record['copy_review_started'] else '待生成文案'
    elif not total or record['result_count'] != total: pending = '待制作图片'
    elif not record['images_confirmed']:pending = '待审核图片'
    elif record['processed_count'] != total: pending = '待去暗水印'
    else: pending = '待核对成稿'
    record.update(task_category=category, pending_step=pending)
    record.pop('copy_body', None)
    return record
