"""Read-only backup of the existing library, then validate upgrade on a copy."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from xhs_assistant.library import Library
from xhs_assistant.storage import Runtime


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root',type=Path,required=True)
    args=parser.parse_args()
    project=Path(__file__).resolve().parents[1]
    root=args.data_root.resolve()
    output=project/'artifacts'/('log-upgrade-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    output.mkdir(parents=True,exist_ok=False)
    database=output/'xhs.sqlite3'
    with closing(sqlite3.connect((root/'xhs.sqlite3').as_uri()+'?mode=ro',uri=True)) as source:
        with closing(sqlite3.connect(database)) as target:source.backup(target)
    with closing(sqlite3.connect(database)) as snapshot:
        version=snapshot.execute('PRAGMA user_version').fetchone()[0]
        assets=snapshot.execute('SELECT path,sha256 FROM assets').fetchall()
        counts={table:snapshot.execute('SELECT count(*) FROM '+table).fetchone()[0]
                for table in ('products','notes','drafts','assets','browser_fill_attempts')}
    files={'xhs.sqlite3':database}
    for relative,digest in assets:
        path=(root/relative).resolve()
        assert path.is_relative_to(root) and relative.startswith('assets/')
        assert hashlib.sha256(path.read_bytes()).hexdigest()==digest,relative
        files[relative]=path
    manifest={'format':1,'schema':version,'created':datetime.now().isoformat(),
              'files':{name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in files.items()}}
    archive=output/'升级前完整资料备份.zip'
    with ZipFile(archive,'x',ZIP_DEFLATED) as z:
        z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False))
        for name,path in files.items():z.write(path,name)
    Library.restore(archive,output/'restored')
    runtime=Runtime(output/'restored')
    try:
        library=Library(runtime)
        health=runtime.db.health().result()
        assert health['schema_version']==9 and health['integrity']=='ok'
        audit=library.audit_assets();assert not audit['damaged']
        for table,count in counts.items():assert library.query('SELECT count(*) AS n FROM '+table)[0]['n']==count
        report={'original_data':str(root),'original_schema':version,'backup':str(archive),
                'verified_copy':str(output/'restored'),'counts':counts,'health':health,
                'damaged_assets':len(audit['damaged']),'passed':True}
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
        print(json.dumps(report,ensure_ascii=False))
    finally:runtime.close()


if __name__=='__main__':main()
