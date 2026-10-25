"""Read-only replay of a specified round's observation-count rejection; no DB/CLI."""
import argparse,json,hashlib,sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.codex_runtime import CodexRuntime

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('round',type=Path);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    directory=args.round.resolve();names=['request.json','result.json','launch.json','process.json','prompt.txt','schema.json','events.jsonl']
    before={name:digest(directory/name) for name in names}
    request=json.loads((directory/'request.json').read_text(encoding='utf-8'))
    result=json.loads((directory/'result.json').read_text(encoding='utf-8'))
    launch=json.loads((directory/'launch.json').read_text(encoding='utf-8'))
    process=json.loads((directory/'process.json').read_text(encoding='utf-8'))
    attached=launch['attached'];observations=result.get('visual_observations')
    replay=SimpleNamespace(observed=[process['session_id']],attached=attached,record={'kind':request['kind']})
    try:CodexRuntime.validate(replay,result)
    except ValueError as exc:error=str(exc)
    else:raise AssertionError('Expected original validation rejection')
    assert '附图' in error and len(observations)!=len(attached)
    assert all(result.get(k)==request[k] for k in ('batch_id','round_id','request_sha256','kind','slot_id'))
    package=directory.parents[1]
    inputs=[dict(role=item.get('role','target'),path=item['path'],hash_matches=digest(package/item['path'])==item['sha256']) for item in attached]
    assert all(item['hash_matches'] for item in inputs)
    assert before=={name:digest(directory/name) for name in names}
    report=dict(round_id=request['round_id'],kind=request['kind'],expected_images=len(attached),returned_observations=len(observations),
                cli_exit_code=process['exit_code'],original_error=process['error'],reproduced_error=error,identities_match=True,inputs=inputs,source_records_unchanged=True,
                ai_requests=0,browser_requests=0,database_opened=False)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=True))

if __name__=='__main__':main()
