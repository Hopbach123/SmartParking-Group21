"""Start the existing worker venv with scoped cache paths and no PG credentials."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--config', type=Path, default=Path('C:/SmartParking-ANPR/worker.secret.json'))
    args = p.parse_args()
    cfg = json.loads(args.config.read_text(encoding='utf8'))
    url = urlsplit(cfg['worker_url'])
    if url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port:
        p.error('Worker must bind authenticated loopback HTTP')
    root = Path(cfg['storage_root']).resolve()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('PG') and not any(x in k.upper() for x in ['PASSWORD', 'DATABASE_URL', 'TEST_URL', 'SPV3_CONFIG', 'SPV3_RECOVERY_'])}
    env.update(SPV3_ANPR_CONFIG=str(args.config.resolve()), TEMP=str(root/'tmp'), TMP=str(root/'tmp'),
               PYTHONDONTWRITEBYTECODE='1', PADDLE_PDX_CACHE_HOME=str(root/'models'), HF_HOME=str(root/'cache/huggingface'))
    raise SystemExit(subprocess.call([str(root/'venv/Scripts/python.exe'), '-B', '-m', 'uvicorn',
        'anpr_worker.server:app', '--app-dir', str(Path(__file__).resolve().parents[1]),
        '--host', '127.0.0.1', '--port', str(url.port), '--no-access-log'], env=env))

if __name__ == '__main__':
    main()
