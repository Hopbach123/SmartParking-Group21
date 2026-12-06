"""Capture real process streams/exit code without overwriting evidence."""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

prefix = Path(sys.argv[1])
command = sys.argv[2:]
prefix.parent.mkdir(parents=True, exist_ok=True)
record = dict(command=command, cwd=str(Path.cwd()), started_at=datetime.now(timezone.utc).isoformat(),
              status='RUNNING', exit_code=None)
record_path = prefix.with_suffix('.command.json')
with record_path.open('x', encoding='utf8') as file:
    json.dump(record, file, indent=2)
with prefix.with_suffix('.stdout.log').open('x', encoding='utf8') as stdout, prefix.with_suffix('.stderr.log').open('x', encoding='utf8') as stderr:
    process = subprocess.Popen(command, stdout=stdout, stderr=stderr)
    record['pid'] = process.pid
    record_path.write_text(json.dumps(record, indent=2), encoding='utf8')
    code = process.wait()
record.update(status='FINISHED', exit_code=code, finished_at=datetime.now(timezone.utc).isoformat())
record_path.write_text(json.dumps(record, indent=2), encoding='utf8')
print(json.dumps(record))
raise SystemExit(code)
