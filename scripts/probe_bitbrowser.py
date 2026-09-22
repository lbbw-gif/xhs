import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xhs_assistant.integrations.bitbrowser import BitBrowser
from xhs_assistant.storage import write_json

parser = argparse.ArgumentParser(description="默认仅列出环境；--sequence 需用户指定窗口")
parser.add_argument("--sequence", type=int)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
try:
    result = BitBrowser().probe(args.sequence)
except Exception as exc:
    result = {"api_or_page_probe_failed": True, "error_type": type(exc).__name__,
              "error": "连接未完成；检查客户端、窗口状态及本地接口。"}
write_json(args.output, result)
print(result)
raise SystemExit(1 if result.get("api_or_page_probe_failed") else 0)
