"""Capture a rollback copy and hashes of source, never private runtime files."""
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=False)
tracked = subprocess.check_output(['git', 'ls-files', '-co', '--exclude-standard', '-z'])
files = sorted({p.decode('utf8') for p in tracked.split(b'\0') if p})
hashes = {}
for name in files:
    p = root / name
    if not p.is_file() or '.env' in p.name and not p.name.endswith('example') or 'secret' in p.name.lower():
        continue
    hashes[name] = hashlib.sha256(p.read_bytes()).hexdigest()
modified = subprocess.check_output([
    'git', 'ls-files', '--modified', '--others', '--exclude-standard', '-z'
]).split(b'\0')
with zipfile.ZipFile(out / 'uncommitted-source.zip', 'x', zipfile.ZIP_DEFLATED) as archive:
    for row in sorted(set(modified)):
        name = row.decode('utf8')
        if name in hashes:
            archive.write(root / name, name)
(out / 'hashes.json').write_text(json.dumps(hashes, indent=2), encoding='utf8')
(out / 'working-tree.txt').write_bytes(subprocess.check_output(['git', 'status', '--short']))
(out / 'source.patch').write_bytes(subprocess.check_output(['git', 'diff', '--binary']))
diagram = json.loads((root / 'device/v3/diagram.json').read_bytes())
(out / 'inventory.json').write_text(json.dumps(dict(parts=diagram['parts'], count=len(diagram['parts'])), indent=2), encoding='utf8')
print(json.dumps(dict(files=len(hashes), inventory=len(diagram['parts']), output=str(out))))
