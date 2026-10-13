"""Read-only source audit. Does not import application code or connect anything."""
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def audit():
    problems = []
    retired = json.loads((ROOT/'docs/caopanshou-retired-files.json').read_text('utf-8'))
    for name in retired['files']:
        if (ROOT/name).exists():
            problems.append('Retired source still present: '+name)
    checked = 0
    for path in (ROOT/'xhs_assistant').rglob('*.py'):
        source = path.read_text('utf-8')
        tree = ast.parse(source, filename=str(path))
        checked += 1
        for node in ast.walk(tree):
            modules = ([n.name for n in node.names] if isinstance(node,ast.Import)
                       else [node.module or '', *(n.name for n in node.names)] if isinstance(node,ast.ImportFrom) else [])
            if any('vl_core' in m or 'vl_publication' in m or 'vl_simulation' in m for m in modules):
                problems.append('Retired import: '+str(path.relative_to(ROOT)))
            if path.name in ('publication.py','publication_state.py','publication_scheduler.py',
                             'publication_plans.py','publication_contracts.py','caopanshou_publication.py',
                             'publication_simulation.py'):
                if any(m.split('.')[0] in ('DrissionPage','playwright','selenium','requests','websocket') for m in modules):
                    problems.append('Browser dependency in host: '+str(path.relative_to(ROOT)))
    return {'passed': not problems, 'python_files_checked': checked,
            'retired_files_checked': len(retired['files']), 'problems': problems,
            'boundary': 'Static source audit only. Offline pipeline implemented; exact E04 scripts integrated; runtime entry enabled for explicit user-selected windows; startup remains disconnected.'}


if __name__ == '__main__':
    result = audit()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result['passed'] else 1)
