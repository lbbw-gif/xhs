"""Persistent desktop data selection, separate from isolated test launches."""
import json
from pathlib import Path
from .storage import data_root


def select_data_directory(base, *, frozen=False, explicit=None, self_test=None, initial=None):
    base = Path(base)
    from . import manual_notes
    if manual_notes.ENABLED and self_test is None and explicit is None:
        base = base / '手动笔记工作区'
    if self_test is not None:
        return data_root(Path(self_test) / 'data'), None
    if explicit is not None:
        return data_root(explicit), None
    settings = base / 'settings.json' if frozen else base / 'artifacts/gui-development/settings.json'
    if initial is not None and not frozen:
        settings = base / 'artifacts/gui-development/source-launcher.json'
    if settings.exists():
        try:
            value = json.loads(settings.read_text(encoding='utf-8-sig'))['data_dir']
            if not isinstance(value, str) or not value.strip() or not Path(value).is_absolute():
                raise ValueError('资料目录必须是绝对路径')
            selected = data_root(value)
            if not (selected / 'xhs.sqlite3').is_file():
                raise ValueError('记住的资料目录不存在或缺少数据库：' + str(selected))
            if (selected / 'RESTORE_FAILED.txt').exists():
                raise ValueError('记住的资料目录含失败的恢复记录')
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise ValueError(f'无法读取已保存的资料目录：{settings}\n{exc}\n未创建空资料库。请恢复该目录，或使用 --data-dir 指定有效目录。') from exc
        return selected, settings
    return data_root(initial or base / 'artifacts/gui-development/data'), settings
