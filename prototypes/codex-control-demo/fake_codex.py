"""Offline test subprocess. Never imported or selected by the normal launcher."""
import json
from pathlib import Path
import sys
import time

from PIL import Image

round_dir, mode, home, session = sys.argv[1:]
root = Path(round_dir)
payload = json.loads((root / 'request.json').read_text(encoding='utf-8'))
sys.stdin.read()
print(json.dumps({'type': 'thread.started', 'thread_id': session}), flush=True)
if mode == 'hang':
    time.sleep(30)
if mode == 'exit':
    raise SystemExit(7)
result = {k: payload[k] for k in ('batch_id', 'stage', 'round_no', 'request_sha256')}
result.update(title='日常素圈耳扣' if payload['stage'] == 'rewrite' else '银色素圈耳扣',
              body='第一段商品描述。\n\n日常搭配参考。' if payload['stage'] == 'rewrite' else '准确的商品描述。',
              topics='#耳扣', feedback_applied=payload['feedback'],
              visual_observations=['第一张商品参考', '第二张商品参考', '第三张目标图'],
              image_status='not_requested', image_path=None, image_tool=None, image_error=None)
if payload['stage'] == 'image':
    result.update(payload['current_candidate'])
    directory = Path(home) / '.codex/generated_images' / session
    directory.mkdir(parents=True)
    image = directory / 'fake.png'
    Image.new('RGB', (40, 50), 'white').save(image)
    result.update(image_status='generated', image_path=str(image.resolve()), image_tool='offline_fake')
if mode == 'wrong_identity':
    result['request_sha256'] = 'wrong'
(root / 'result.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
print(json.dumps({'type': 'turn.completed'}), flush=True)
