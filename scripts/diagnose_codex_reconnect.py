"""Read-only evidence for a completed CLI turn misclassified after reconnect notices."""
import argparse,json,hashlib,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xhs_assistant.codex_records_ui import legacy_input_note,obj,read

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('round',type=Path);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    directory=args.round.resolve();names=['request.json','result.json','events.jsonl','process.json','launch.json','started.json']
    before={name:digest(directory/name) for name in names}
    process=obj(directory/'process.json');result=obj(directory/'result.json');launch=obj(directory/'launch.json');started=obj(directory/'started.json')
    note=legacy_input_note(directory);assert note and result['image_status']=='unavailable'
    package=directory.parents[1]
    assert all(digest(package/v['path'])==v['sha256'] for v in launch['attached'])
    generated=Path.home()/'.codex/generated_images'/process['session_id']
    low=started['started_epoch']-2;high=started['started_epoch']+process['elapsed_seconds']+2
    fresh=[p.name for p in generated.rglob('*') if p.is_file() and low<=p.stat().st_mtime<=high]
    assert before=={name:digest(directory/name) for name in names}
    report=dict(original_state=process['state'],exit_code=process['exit_code'],actual_image_status=result['image_status'],
                explanation=note,image_tool=result['image_tool'],image_path=result['image_path'],generated_files_in_round_window=fresh,
                original_files_unchanged=True,reference_hashes_match=True,ai_requests=0,browser_requests=0,database_opened=False)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=True))

if __name__=='__main__':main()
