"""Read-only supplemental evidence audit; never imports or executes captured code."""
from __future__ import annotations

import argparse
import dis
import hashlib
import json
from pathlib import Path
import re
from types import SimpleNamespace


def parse_table(blob: bytes) -> list[dict]:
    # CPython v3.12.0 Lib/dis.py:378-400: start is absolute, NOT cumulative.
    cursor = 0

    def varint() -> int:
        nonlocal cursor
        byte = blob[cursor]
        cursor += 1
        value = byte & 63
        while byte & 64:
            byte = blob[cursor]
            cursor += 1
            value = (value << 6) | (byte & 63)
        return value

    entries = []
    while cursor < len(blob):
        start = varint() * 2
        length = varint() * 2
        target = varint() * 2
        dl = varint()
        entries.append(dict(start=start, end=start + length, target=target,
                            depth=dl >> 1, lasti=bool(dl & 1)))
    return entries


def audit(root: Path) -> dict:
    root = root.resolve()
    files = []
    for line in (root / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-f]{64})\s+(\d+)\s+(\d+)\s+(.+)", line)
        if not match:
            raise ValueError("Invalid manifest line")
        sha, size, _, relative = match.groups()
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Manifest path escapes evidence directory")
        data = path.read_bytes()
        files.append(dict(path=relative, matches=hashlib.sha256(data).hexdigest() == sha
                          and len(data) == int(size), sha256=hashlib.sha256(data).hexdigest()))
    source = root / "raw/cap05/backend_xhs_publish_note_v2.catalogue.json"
    catalogue = json.loads(source.read_text(encoding="utf-8"))
    objects = []
    for obj in catalogue["catalogue"]:
        blob = bytes.fromhex(obj["exceptiontable_hex"])
        entries = parse_table(blob)
        reference = [dict(e._asdict()) for e in dis._parse_exception_table(
            SimpleNamespace(co_exceptiontable=blob))]
        size = obj["code_len"]
        valid = all(0 <= e["start"] < e["end"] <= size and
                    0 <= e["target"] < size and
                    all(e[k] % 2 == 0 for k in ("start", "end", "target"))
                    for e in entries)
        objects.append(dict(name=obj["co_qualname"], code_len=size,
                            raw_hash_valid=hashlib.sha256(blob).hexdigest() == obj["exceptiontable_sha256"],
                            agrees_with_stdlib=entries == reference,
                            within_code_and_word_aligned=valid, entries=entries,
                            replacement_character_constants=[c["i"] for c in obj["co_consts"]
                                                             if "\ufffd" in c["repr"]]))
    return dict(source=str(root), manifest_count=len(files),
                manifest_mismatches=[f for f in files if not f["matches"]],
                catalogue_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                objects=objects,
                limit="Static decoding only; instruction boundaries, protected runtime semantics and full call graph still require review")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"manifest_count": result["manifest_count"],
                      "mismatches": result["manifest_mismatches"],
                      "objects": len(result["objects"]),
                      "valid_tables": sum(o["within_code_and_word_aligned"] for o in result["objects"]),
                      "stdlib_matches": sum(o["agrees_with_stdlib"] for o in result["objects"])}, ensure_ascii=False))
