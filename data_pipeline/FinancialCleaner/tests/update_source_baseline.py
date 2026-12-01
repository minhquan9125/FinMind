"""Pin source hashes from a reviewed Git revision, never from the working tree."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]
DESTINATION = Path(__file__).parent/'fixtures/source-hashes.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revision', required=True, help='Reviewed source-data commit')
    args = parser.parse_args()
    revision = subprocess.check_output(['git','rev-parse','--verify',args.revision+'^{commit}'],cwd=ROOT,text=True).strip()
    names = subprocess.check_output(['git','ls-tree','-r','--name-only',revision,'--','data/normalized'],cwd=ROOT,text=True).splitlines()
    names = sorted(name for name in names if name.endswith('.json')) + ['backend/src/financial/mapping.py']
    hashes = {}
    for name in names:
        blob = subprocess.check_output(['git','show',revision+':'+name],cwd=ROOT)
        canonical = blob.replace(b'\r\n',b'\n')
        hashes[name] = hashlib.sha256(canonical).hexdigest()
    DESTINATION.parent.mkdir(parents=True,exist_ok=True)
    DESTINATION.write_text(json.dumps(dict(schema_version=1,source_commit=revision,
        normalization='CRLF to LF; all other bytes preserved',files=hashes),indent=2)+'\n',encoding='utf-8')


if __name__ == '__main__': main()
