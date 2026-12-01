import json
from uuid import NAMESPACE_URL, uuid5

import pytest
from PIL import Image

from test_codex_formal import fake, sample
from test_codex_queue import notes, pump, setup_queue
from content_fixtures import reviewed
from xhs_assistant import codex_sessions
from xhs_assistant.codex_queue import COPY_REQUIRED, KEY, CodexQueue
from xhs_assistant.codex_runtime import CodexRuntime
from xhs_assistant.content_progress import ContentProgress
from xhs_assistant.copywriting import Copywriting
from xhs_assistant.importers import Candidate, ImageInput


def test_bundle_runs_copy_then_images_without_copy_confirmation_and_keeps_audit_gate(sample, tmp_path):
    _, library, track, draft = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    progress = ContentProgress(library)
    before = progress.state(track, draft)['copy_revision']
    ready = []
    queue.copy_ready.connect(lambda batch: ready.append(('copy', batch)))
    queue.image_ready.connect(lambda batch, slot: ready.append(('image', batch)))
    try:
        queue.submit(runtime.jobs.production.list_drafts(track), 'bundle', [])
        pump(lambda: not queue.pending)
        item, = queue.items
        assert item['state'] == 'succeeded'
        assert [(row['kind'], row['state']) for row in runtime.jobs.rounds(item['batch'])] == [
            ('copy', 'succeeded'), ('image', 'succeeded')]
        assert ready == [('copy', item['batch']), ('image', item['batch'])]
        assert progress.state(track, draft)['copy_revision'] == before
        with pytest.raises(ValueError, match='审核确认'):
            progress.require_reviewed(track, draft)
    finally:
        queue.shutdown()


def seed_redos(runtime, queue, records):
    queue.submit(records, 'bundle', [])
    pump(lambda: not queue.pending)
    for row in records:
        batch = runtime.jobs.latest(row['id'])['id']
        slot = runtime.jobs.images(batch)[0]['slot_id']
        runtime.jobs.select_image(batch, slot, redo=True, feedback='只改这张')


def test_append_redo_preempts_queued_bulk_items(sample, tmp_path):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    redo, *bulk = notes(runtime.jobs, track, 6)
    try:
        seed_redos(runtime, queue, [redo])
        starts = []
        old_adapter = runtime.override

        def record_start(args, target, payload, session):
            starts.append(runtime.jobs.batch(payload['batch_id'])['draft_id'])
            return old_adapter(args, target, payload, session)

        runtime.override = record_start
        queue.submit(bulk[:-1], 'bundle', [])
        queue.dispatch()
        active_before = {item['draft'] for item, _ in queue.active.values()}
        assert active_before and redo['id'] not in active_before
        assert queue.enqueue_redo(redo) == (1, 1)
        queue.submit(bulk[-1:], 'copy', ['title'])
        queue.submit(bulk[-1:], 'copy', ['title'])
        assert len(queue.items) == len(bulk) + 1
        item = queue.state_for(redo['id'])
        assert item['priority'] == 0 and queue.busy_slots(redo['id'])
        pump(lambda: not queue.pending)
        assert starts.index(redo['id']) < starts.index(bulk[-1]['id'])
        assert all(item['state'] == 'succeeded' for item in queue.items)
    finally:
        queue.shutdown()


def test_enqueue_all_redos_collects_across_multiple_notes_same_product(sample, tmp_path):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    rows = notes(runtime.jobs, track, 2)
    other = library.save_product(track, 'other')
    production = runtime.jobs.production
    foreign, = production.create_plan(production.preview(track, other, 'boost', None, 1))
    other_record = next(row for row in production.list_drafts(track) if row['id'] == foreign)
    try:
        seed_redos(runtime, queue, rows)
        with pytest.raises(ValueError, match='同一商品'):
            queue.enqueue_all_redos([*rows, other_record])
        assert queue.enqueue_all_redos(rows) == (2, 2)
        with pytest.raises(ValueError, match='其他商品'):
            queue.submit([other_record], 'bundle', [])
        assert all(item['mode'] == 'redo' and item['priority'] == 0 for item in queue.items)
        pump(lambda: not queue.pending)
        assert all(item['state'] == 'succeeded' for item in queue.items)
    finally:
        queue.shutdown()


def test_failed_round_does_not_block_other_notes_and_explicit_retry_resumes_from_failed_step(sample, tmp_path):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    photo = ImageInput(str(tmp_path/'product.png'))
    other_photo = tmp_path/'second.png'
    Image.new('RGB', (70, 80), 'green').save(other_photo)
    library.import_items(track, [Candidate('note', 'two', '双图', '正文', images=[photo, ImageInput(str(other_photo))],
                                          source_key='two', fingerprint='two')])
    production = runtime.jobs.production
    product = production.list_drafts(track)[0]['product_id']
    versions = library.list_notes(track)
    source = next(row for row in versions if row['title'] == '双图')
    version = library.note_versions(source['id'])[0]
    preview = production.preview(track, product, 'boost', None, 2)
    preview['entries'] = [dict(source_version_id=version['id'], images=json.loads(version['images'])) for _ in range(2)]
    created = production.create_plan(preview)
    rows = [row for row in production.list_drafts(track) if row['id'] in created]
    selected = rows[0]['id']
    ok, generated = fake(tmp_path, 'variant')
    broken, _ = fake(tmp_path, 'needs_input')
    fail = True

    def invoke(args, target, payload, session):
        batch = runtime.jobs.batch(payload['batch_id'])
        group = runtime.jobs.shared_session(batch['id'])
        session = session or str(uuid5(NAMESPACE_URL, group['group_id']))
        should_fail = (fail and batch['draft_id'] == selected and payload['kind'] == 'image'
                       and payload['round_no'] == 3)
        return (broken if should_fail else ok)(args, target, payload, session)

    runtime.override, runtime.generated_root = invoke, generated
    queue = CodexQueue(runtime, None)
    try:
        queue.submit(rows, 'bundle', [])
        pump(lambda: not queue.pending)
        item = queue.state_for(selected)
        assert item['state'] == 'failed' and item['done'] == 2
        other = queue.state_for(rows[1]['id'])
        assert other['state'] == 'succeeded', other['error']
        queue.shutdown()
        queue = CodexQueue(runtime, None)
        queue.resume()
        pump(lambda: not queue.enabled)
        assert len(runtime.jobs.rounds(item['batch'])) == 3
        fail = False
        assert queue.retry_failed([item['id']]) == 1
        pump(lambda: not queue.pending)
        assert queue.state_for(selected)['state'] == 'succeeded'
        first_copy, first_image, failed_image, retried_image = runtime.jobs.rounds(item['batch'])
        assert failed_image['slot_id'] == retried_image['slot_id'] != first_image['slot_id']
        assert first_copy['kind'] == 'copy'
    finally:
        queue.shutdown()


def test_retry_reconciles_an_already_saved_round_after_interruption(sample, tmp_path):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    try:
        queue.submit(runtime.jobs.production.list_drafts(track), 'copy', ['title'])
        pump(lambda: not queue.pending)
        item, = queue.items
        saved, = runtime.jobs.rounds(item['batch'])
        item.update(state='running', done=0, round_id=saved['id'])
        queue.save()
        queue.shutdown()
        queue = CodexQueue(runtime, None)
        assert queue.items[0]['state'] == 'failed'
        assert queue.paused is False
        queue.retry_failed()
        assert queue.items[0]['state'] == 'succeeded'
        assert len(runtime.jobs.rounds(item['batch'])) == 1
    finally:
        queue.shutdown()


def test_opening_old_queue_skips_preflight_rejection_for_already_approved_images(sample, tmp_path):
    _, library, track, draft = sample
    reviewed(library, track, draft)
    base = dict(draft=draft, track=track, state='failed', done=0, rounds=[])
    library.db.set(KEY, json.dumps(dict(kind='image', items=[
        dict(base, error=COPY_REQUIRED), dict(base, error='Actual generation failure', round_id='image-round'),
    ])))
    queue = setup_queue(CodexRuntime(library), tmp_path)
    try:
        obsolete, actual = queue.items
        assert obsolete['state'] == 'skipped' and obsolete['previous_error'] == COPY_REQUIRED
        assert actual['state'] == 'failed'
        assert not queue.pending and not queue.running
    finally:
        queue.shutdown()


def test_retry_with_archived_package_requires_resubmission(sample, tmp_path):
    _, library, track, draft = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    try:
        queue.submit(runtime.jobs.production.list_drafts(track), 'copy', ['title'])
        queue.pause()
        item, = queue.items
        old_batch = item['batch']
        runtime.jobs.prepare(track, draft, queue.data['config'])
        queue.resume()
        pump(lambda: not queue.pending)
        assert item['state'] == 'failed' and item['requires_resubmit']
        assert '已归档' in item['error']
        assert not queue.can_retry(item)
        skipped = []
        assert queue.retry_failed([item['id']], skipped=skipped) == 0
        assert skipped == ['需打开笔记修正后重新提交']
        assert not runtime.jobs.rounds(old_batch)
    finally:
        queue.shutdown()


@pytest.mark.parametrize('legacy_request', [False, True])
def test_image_round_accepts_receipt_after_copy_edit_and_shared_lane_continues(sample, tmp_path, legacy_request):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    jobs = runtime.jobs
    first, second = notes(jobs, track, 2)
    progress = ContentProgress(library)
    for row in (first, second):
        state = progress.state(track, row['id'])
        progress.confirm(track, row['id'], 'copy', state['copy_revision'])
    try:
        assert queue.submit([first], 'image', []) == (1, 1)
        queue.dispatch()
        item = queue.state_for(first['id'])
        record = jobs.round(item['round_id'])
        assert 'copy_revision' not in json.loads(record['request'])
        assert queue.submit([second], 'image', []) == (1, 1)
        other = queue.state_for(second['id'])
        assert jobs.shared_session(item['batch'])['group_id'] == jobs.shared_session(other['batch'])['group_id']

        copy = Copywriting(library)
        current = copy.get(track, first['id'])['current']
        if legacy_request:
            library.db.submit(lambda c: c.execute(
                "UPDATE codex_rounds SET request=json_set(request,'$.copy_revision',?) WHERE id=?",
                (current['revision'], record['id']))).result()
        copy.save(track, first['id'], current['revision'], {'body': '出图期间保存的新正文'})
        pump(lambda: not queue.pending)
        assert all(entry['state'] == 'succeeded' for entry in queue.items), queue.items
        assert len(jobs.images(item['batch'])) == len(jobs.images(other['batch'])) == 1
        assert not runtime.pending_handoff(item['batch'])
        assert not progress.state(track, first['id'])['copy']
    finally:
        queue.shutdown()


@pytest.mark.parametrize('retry', [False, True])
def test_queue_skips_removed_slot_and_accepts_reordered_survivors(sample, tmp_path, retry):
    _, library, track, draft = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    jobs = runtime.jobs
    production = jobs.production
    photos = [tmp_path / f'extra-{i}.png' for i in range(2)]
    for path, color in zip(photos, ['green', 'blue']):
        Image.new('RGB', (70, 80), color).save(path)
    library.import_items(track, [Candidate(
        'note', 'three', '三图', '正文',
        images=[ImageInput(str(path)) for path in (tmp_path / 'product.png', *photos)],
        source_key='three', fingerprint='three')])
    source = next(row for row in library.list_notes(track) if row['title'] == '三图')
    version = library.note_versions(source['id'])[0]
    detail = production.detail(track, draft)
    production.change_reference(track, draft, detail['draft']['revision'], version['id'], json.loads(version['images']))
    row, = production.list_drafts(track)
    ok = runtime.override
    broken, _ = fake(tmp_path, 'needs_input')
    started = []
    slots = [slot['id'] for slot in production.detail(track, draft)['slots'] if slot['active']]

    def launch(args, path, payload, session):
        if payload['kind'] == 'image':
            started.append(payload['slot_id'])
        if retry and payload['slot_id'] == slots[1]:
            return broken(args, path, payload, session)
        return ok(args, path, payload, session)

    runtime.override = launch
    try:
        assert queue.submit([row], 'bundle', []) == (1, 3)
        item, = queue.items
        if retry:
            pump(lambda: not queue.pending)
            assert item['state'] == 'failed' and item['done'] == 2
        else:
            queue.image_ready.connect(lambda *_: queue.pause())
            pump(lambda: queue.paused)
            assert item['done'] == 2
            queue.image_ready.disconnect()
        detail = production.detail(track, draft)
        production.set_active(track, draft, detail['draft']['revision'], slots[1], False)
        detail = production.detail(track, draft)
        production.reorder(track, draft, detail['draft']['revision'], [slots[2], slots[0]])
        if retry:
            assert queue.retry_failed([item['id']]) == 1
        else:
            queue.resume()
        pump(lambda: not queue.pending)
        assert item['state'] == 'succeeded' and item['done'] == len(item['rounds']) == 3
        assert item['expected']['image'] == production.detail(track, draft)['draft']['revision']
        assert started == ([slots[0], slots[1], slots[2]] if retry else [slots[0], slots[2]])
        assert {image['slot_id'] for image in jobs.images(item['batch'])} == {slots[0], slots[2]}
        assert 'round_id' not in item
    finally:
        queue.shutdown()


def test_queue_completes_when_all_requested_images_are_removed(sample, tmp_path):
    _, library, track, draft = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    jobs = runtime.jobs
    try:
        progress = ContentProgress(library)
        progress.confirm(track, draft, 'copy', progress.state(track, draft)['copy_revision'])
        assert queue.submit(jobs.production.list_drafts(track), 'image', []) == (1, 1)
        queue.pause()
        detail = jobs.production.detail(track, draft)
        jobs.production.set_active(track, draft, detail['draft']['revision'], detail['slots'][0]['id'], False)
        queue.resume()
        pump(lambda: not queue.pending)
        item, = queue.items
        assert item['state'] == 'succeeded' and item['rounds'] == []
        assert not jobs.rounds(item['batch'])
        assert progress.state(track, draft)['copy']
    finally:
        queue.shutdown()


@pytest.mark.parametrize('copy_state', ['confirmed', 'candidate', 'candidate_after_replace', 'missing'])
def test_bundle_fields_only_apply_to_missing_copy(sample, tmp_path, copy_state):
    _, library, track, draft = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    jobs = runtime.jobs
    try:
        row, = jobs.production.list_drafts(track)
        if copy_state == 'confirmed':
            progress = ContentProgress(library)
            progress.confirm(track, draft, 'copy', progress.state(track, draft)['copy_revision'])
        elif copy_state in ('candidate', 'candidate_after_replace'):
            queue.submit([row], 'copy', ['title'])
            pump(lambda: not queue.pending)
            old = jobs.latest(draft)['id']
            candidate, = jobs.copies(old)
            assert candidate['adopted_revision'] is None
            if copy_state == 'candidate_after_replace':
                detail = jobs.production.detail(track, draft)
                jobs.production.change_reference(track, draft, detail['draft']['revision'],
                                                 detail['source']['id'], [detail['slots'][0]['source_asset_id']])
        fields = ['title', 'body', 'topics'] if copy_state == 'confirmed' else ['title']
        queue.submit([row], 'bundle', fields)
        queue.pause()
        item, = queue.items
        if copy_state == 'missing':
            copy_round, image_round = item['rounds']
            assert copy_round == dict(kind='copy', fields=fields)
        else:
            image_round, = item['rounds']
        assert image_round['kind'] == 'image'
        if copy_state == 'candidate_after_replace':
            assert item['batch'] != old
            carried, = jobs.copies(item['batch'])
            assert carried['round_id'] == candidate['round_id']
            assert carried['values_json'] == candidate['values_json'] and carried['adopted_revision'] is None
    finally:
        queue.shutdown()


def test_resubmitting_rebuilds_replaced_media_and_clears_same_note_failure_on_append(sample, tmp_path):
    _, library, track, draft = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    jobs = runtime.jobs
    production = jobs.production
    try:
        row, = production.list_drafts(track)
        queue.submit([row], 'image', [])
        queue.timer.stop()
        rejected, = queue.items
        assert rejected['state'] == 'failed' and rejected['error'] == COPY_REQUIRED
        old_batch = jobs.latest(draft)
        detail = production.detail(track, draft)
        slot, = detail['slots']
        production.change_reference(track, draft, detail['draft']['revision'], detail['source']['id'],
                                    [slot['source_asset_id']])
        progress = ContentProgress(library)
        progress.confirm(track, draft, 'copy', progress.state(track, draft)['copy_revision'])
        queue.submit(notes(jobs, track, 1), 'bundle', [])
        queue.pause()
        assert queue.submit([row], 'image', []) == (1, 1)
        new, = [item for item in queue.items if item['draft'] == draft]
        assert new['state'] == 'queued' and new['batch'] != old_batch['id']
        assert not jobs.batch(old_batch['id'])['active']
        queue.resume()
        pump(lambda: not queue.pending)
        assert all(item['state'] == 'succeeded' for item in queue.items), queue.items
    finally:
        queue.shutdown()


def test_cancel_item_rolls_back_both_queue_and_session_release_on_error(sample, tmp_path, monkeypatch):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    try:
        queue.submit(runtime.jobs.production.list_drafts(track), 'copy', ['title'])
        item, = queue.items
        saved_queue = library.db.get(KEY)
        saved_sessions = library.db.get(codex_sessions.KEY)
        release = codex_sessions.release_unused

        def fail_after_release(connection, batches):
            assert connection.in_transaction
            release(connection, batches)
            raise OSError('simulated storage failure')

        with monkeypatch.context() as patch:
            patch.setattr(codex_sessions, 'release_unused', fail_after_release)
            with pytest.raises(OSError, match='simulated storage failure'):
                queue.cancel_item(item['id'])
        assert library.db.get(KEY) == saved_queue
        assert library.db.get(codex_sessions.KEY) == saved_sessions
        assert item['state'] == 'queued' and queue.enabled and queue.timer.isActive()
        queue.cancel_item(item['id'])
        assert json.loads(library.db.get(KEY))['items'][0]['state'] == 'cancelled'
        assert not json.loads(library.db.get(codex_sessions.KEY))['groups']
    finally:
        queue.shutdown()


def test_dismissing_codex_failure_keeps_the_package_and_persists_removal(sample, tmp_path):
    _, library, track, draft = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    try:
        records = runtime.jobs.production.list_drafts(track)
        assert queue.submit(records, 'image', []) == (0, 0)
        failed, = queue.items
        batch = runtime.jobs.latest(draft)
        assert failed['requires_resubmit']
        assert queue.dismiss_item(failed['id'])
        assert not queue.dismiss_item(failed['id'])
        assert json.loads(library.db.get(KEY))['items'] == []
        assert runtime.jobs.latest(draft) == batch
        assert queue.submit(records, 'copy', ['title']) == (1, 0)
        assert not queue.dismiss_item(queue.items[0]['id'])
    finally:
        queue.shutdown()


def test_redo_merge_validation_failure_does_not_duplicate_queue_entries(sample, tmp_path):
    _, library, track, _ = sample
    runtime = CodexRuntime(library)
    queue = setup_queue(runtime, tmp_path)
    first, second = notes(runtime.jobs, track, 2)
    try:
        seed_redos(runtime, queue, [first, second])
        assert queue.submit([first, second], 'copy', ['title']) == (2, 0)
        queue.pause()

        # Mutate first's copy revision so redo merge hits expected mismatch.
        copy = Copywriting(library)
        current = copy.get(track, first['id'])['current']
        copy.save(track, first['id'], current['revision'],
                  dict(title='合并前已修改标题', body=current['body'], topics=current['topics']))

        # Single-note enqueue_redo raises instead of adding a duplicate failed row.
        with pytest.raises(ValueError, match='图文已变化'):
            queue.enqueue_redo(first)
        assert [item['state'] for item in queue.items if item['draft'] == first['id']] == ['queued']

        # Multi-note enqueue_all_redos marks old item failed in-place without duplicating entries.
        queue.enqueue_all_redos([first, second])
        first_items = [item for item in queue.items if item['draft'] == first['id']]
        second_items = [item for item in queue.items if item['draft'] == second['id']]
        assert len(first_items) == 1 and first_items[0]['state'] == 'failed' and first_items[0]['requires_resubmit']
        assert len(second_items) == 1 and second_items[0]['mode'] == 'redo' and second_items[0]['state'] == 'queued'
    finally:
        queue.shutdown()
