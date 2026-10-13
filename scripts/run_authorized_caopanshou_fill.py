"""Explicitly authorized, one-shot fill test. No screenshot or page observer.

Reads an approved local snapshot without opening the application database for
writes. Browser operations belong exclusively to the existing operator core.
Never invoke from normal startup or offline regression.
"""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from threading import Event, Timer
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--review-id', required=True)
    parser.add_argument('--sequence', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--approved-fill-only', action='store_true')
    args = parser.parse_args()
    if not args.approved_fill_only or args.sequence <= 0:
        parser.error('Separate user authorization for this window and review is required')
    root = args.data_dir.resolve()
    with sqlite3.connect((root / 'xhs.sqlite3').as_uri() + '?mode=ro', uri=True) as conn:
        conn.execute('PRAGMA query_only=ON')
        row = conn.execute('''SELECT r.snapshot,r.image_revision,r.copy_revision,
            d.revision,c.revision FROM reviews r JOIN drafts d ON d.id=r.draft_id
            JOIN copy_drafts c ON c.draft_id=d.id WHERE r.id=? AND r.valid=1''',
            (args.review_id,)).fetchone()
        if row is None or row[1:3] != row[3:5]:
            raise ValueError('Approved snapshot missing or changed')
        snapshot = json.loads(row[0])
    images = sorted(snapshot['images'], key=lambda item: item['position'])
    if not images or not snapshot['copy']['title'] or not snapshot['copy']['body']:
        raise ValueError('Incomplete approved content')
    for item in images:
        path = root / item['path']
        if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Image integrity mismatch')
    folder = args.output.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    paths = []
    for index, item in enumerate(images):
        source = root / item['path']
        dest = folder / f'{index + 1:02d}{source.suffix}'
        shutil.copyfile(source, dest)
        if hashlib.sha256(dest.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Frozen image integrity mismatch')
        paths.append(str(dest))
    from xhs_assistant.topics import parse_topics
    from xhs_assistant.publication_contracts import PublishJob
    from xhs_assistant.caopanshou_core.runtime import prepare_fill_scope
    from xhs_assistant.caopanshou_core.entry import execute
    def write(name, value):
        (folder / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    write('authorization.json', {'sequence': args.sequence, 'review_id': args.review_id,
        'fill_only': True, 'bind_product': False, 'capture_failures': False,
        'page_observer': False, 'source_database_read_only': True})
    stop = Event()
    timer = Timer(300, stop.set)
    timer.daemon = True
    def notify(stage):
        # Stage enums only; no DOM, screenshots, account details or exception text.
        if stage == 'submit_intent':
            raise RuntimeError('Publication forbidden in this run')
        with (folder / 'stages.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'stage': stage}) + '\n')
        print('stage=' + stage, flush=True)
    try:
        scope = prepare_fill_scope(args.sequence, args.review_id, explicitly_approved=True)
        copy = snapshot['copy']
        job = PublishJob(args.review_id, args.sequence, scope.profile_id, tuple(paths),
            tuple(item['sha256'] for item in images), copy['title'], copy['body'],
            tuple(parse_topics(copy['topics'])), False, None)
        write('frozen-job.json', asdict(job))
        timer.start()
        result = execute(job, stop, notify, uuid4().hex, fill_only=True,
            folder=folder, fill_test_scope=scope, capture_failures=False)
    except Exception as exc:
        result = {'status': 'failed', 'attempted': False, 'exception_class': type(exc).__name__}
    finally:
        timer.cancel()
    write('result.json', result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result.get('filled') and not result.get('attempted') else 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
