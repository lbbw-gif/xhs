"""Manually authorized one-shot runner. Never invoked by ordinary tests or GUI."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xhs_assistant.scoped_publication import PublicationScope, ScopedPublication, ScopedWindow4Publisher
from xhs_assistant.storage import Runtime, write_json
from xhs_assistant.library import Library, now


class StopFile:
    def __init__(self, path): self.path = path
    def is_set(self): return self.path.exists()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--scope', required=True, type=Path)
    parser.add_argument('--execute-authorized-single-note', action='store_true')
    parser.add_argument('--resume-filled-attempt',type=Path)
    args = parser.parse_args()
    if not args.execute_authorized_single_note:
        parser.error('Only run after explicit single-note publication authorization.')
    config = json.loads(args.scope.read_text('utf-8'))
    scope = PublicationScope(json.dumps(config['snapshot'],ensure_ascii=False), json.dumps(config['account'],ensure_ascii=False))
    output = args.scope.parent
    stop = StopFile(output/'STOP')
    runtime = Runtime(Path(config['data_root']))
    started = time.monotonic()
    try:
        # An existing run cannot be repeated even if interrupted before its result file.
        with (output/'execution-once.json').open('x',encoding='utf-8') as f:
            json.dump({'at':now(),'draft_id':scope.snapshot['draft_id']},f)
        library = Library(runtime)
        service = ScopedPublication(library,scope)
        attempt = service.prepare(scope.snapshot['track_id'], scope.snapshot['draft_id'], scope.account)
        write_json(output/'attempt.json',attempt)
        adapter = ScopedWindow4Publisher(scope,output,attempt['id'],stop)
        last_message = None
        def progress(message):
            nonlocal last_message
            if message == last_message: return
            last_message = message
            print(message,flush=True)
            with (output/'events.jsonl').open('a',encoding='utf-8') as f:
                f.write(json.dumps({'at':now(),'message':message},ensure_ascii=False)+'\n')
        if args.resume_filled_attempt:
            prior=json.loads((args.resume_filled_attempt/'attempt.json').read_text('utf-8'))
            verified=json.loads((args.resume_filled_attempt/'verified-content.json').read_text('utf-8'))
            result=service.resume_verified(attempt,adapter,stop,prior,verified,progress)
        else:
            result = service.run(attempt,adapter,stop,progress)
        records = library.query('SELECT * FROM publication_records WHERE id=?',(attempt['id'],))
        history = library.query('SELECT * FROM browser_fill_attempts WHERE id=?',(attempt['id'],))
        write_json(output/'result.json',{'at':now(),'message':result,'elapsed_seconds':round(time.monotonic()-started,2),
                                       'records':records,'attempts':history})
        print(result,flush=True)
    finally:
        runtime.close()


if __name__ == '__main__': main()
