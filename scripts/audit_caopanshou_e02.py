"""Static JSON/byte audit using CPython 3.12; never loads target code objects."""
import argparse
import dis
import hashlib
import json
from pathlib import Path
import re
import sys

from audit_caopanshou_e01 import parse_table


def audit(root):
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError("Use Python 3.12 for the captured opcode format")
    root = root.resolve()
    manifest = []
    for line in (root / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        sha, size, name = re.fullmatch(r"([0-9a-f]{64})\s+(\d+)\s+(.+)", line).groups()
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Manifest path escapes root")
        data = path.read_bytes()
        manifest.append(dict(path=name, matches=len(data) == int(size) and
                             hashlib.sha256(data).hexdigest() == sha))
    current_package = (root / "P0/raw/backend_xhs_publish_note_v2.catalogue.json").is_file()
    source = root / ("P0/raw/backend_xhs_publish_note_v2.catalogue.json" if current_package else
                     "copies/raw__cap08__backend_xhs_publish_note_v2.catalogue.json")
    catalogue = json.loads(source.read_text(encoding="utf-8"))
    listing_path = root / ("P0/listings/backend_xhs_publish_note_v2.listing.txt" if current_package else
                           "copies/listings__backend_xhs_publish_note_v2.listing.txt")
    listing = listing_path.read_text(encoding="utf-8")
    listing_hashes = dict(re.findall(r"# OBJECT ([^\r\n]+).*?#   (?:code sha256|code_hex_sha256)\s+: ([0-9a-f]{64})", listing, re.S))
    objects = []
    for obj in catalogue["catalogue"]:
        code = bytes.fromhex(obj["code_hex"])
        rows = []
        for offset, opcode, arg in dis._unpack_opargs(code):
            base = dis._deoptop(opcode)
            name = dis.opname[base]
            info = ""
            target = None
            if arg is not None:
                if base in dis.hasjrel:
                    target = offset + 2 + 2 * dis._inline_cache_entries[base] + (arg * (-2 if "JUMP_BACKWARD" in name else 2))
                if base in dis.hasconst:
                    info = obj["co_consts"][arg]["repr"]
                elif base in dis.hasname:
                    index = arg // (2 if name in ("LOAD_GLOBAL", "LOAD_ATTR") else 4 if name == "LOAD_SUPER_ATTR" else 1)
                    info = obj["co_names"][index]["repr"]
                elif base in dis.haslocal and arg < len(obj["co_varnames"]):
                    info = obj["co_varnames"][arg]
            rows.append(dict(offset=offset, opcode=name, arg=arg, info=info, target=target))
        entries = parse_table(bytes.fromhex(obj["exceptiontable_hex"]))
        offsets = {row["offset"] for row in rows}
        valid = all(e["start"] in offsets and e["end"] in offsets | {len(code)} and
                    e["target"] in offsets and e["start"] < e["end"] for e in entries)
        objects.append(dict(name=obj["co_qualname"], code_sha256=hashlib.sha256(code).hexdigest(),
                            code_hash_matches=hashlib.sha256(code).hexdigest() == obj["code_sha256"],
                            listing_hash=listing_hashes.get(obj["co_qualname"]),
                            listing_matches=listing_hashes.get(obj["co_qualname"]) == obj["code_sha256"],
                            exception_boundaries_valid=valid,
                            instrumented=[r for r in rows if r["opcode"].startswith("INSTRUMENTED_")],
                            entries=entries, instructions=rows))
    return dict(source=str(root), python=sys.version, catalogue_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                manifest=manifest, objects=objects,
                limitation="Static decoding only; no captured application or supplied tool executed; no runtime type or browser behavior verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(dict(manifest_matches=sum(x["matches"] for x in result["manifest"]),
                         manifest_count=len(result["manifest"]), objects=len(result["objects"]),
                         hash_matches=sum(x["code_hash_matches"] for x in result["objects"]),
                         valid_exception_tables=sum(x["exception_boundaries_valid"] for x in result["objects"]),
                         listing_mismatches=sum(not x["listing_matches"] for x in result["objects"]),
                         instrumented_objects=sum(bool(x["instrumented"]) for x in result["objects"]))))
