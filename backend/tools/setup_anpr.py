"""Install the CPU OCR worker outside the backend environment and source tree."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import venv

REPO = Path(__file__).resolve().parents[2]

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, default=Path('C:/SmartParking-ANPR'))
    p.add_argument('--port', type=int, default=58110)
    p.add_argument('--skip-install', action='store_true')
    args = p.parse_args()
    root = args.root.resolve()
    if root == REPO or root.is_relative_to(REPO):
        p.error('OCR environment/model storage must be outside the repository')
    for name in ['cache', 'models', 'tmp', 'logs', 'images', 'datasets', 'evidence', 'checkpoints', 'benchmarks']:
        (root / name).mkdir(parents=True, exist_ok=True)
    python = root / 'venv/Scripts/python.exe'
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(root / 'venv')
    env = dict(os.environ, TEMP=str(root/'tmp'), TMP=str(root/'tmp'), PIP_CACHE_DIR=str(root/'cache/pip'))
    if not args.skip_install:
        requirements=REPO/'backend/requirements-anpr-lock.txt'
        if not requirements.exists():requirements=REPO/'backend/requirements-anpr.txt'
        subprocess.run([str(python), '-m', 'pip', 'install', '--disable-pip-version-check', '-r',
                        str(requirements)], env=env, check=True)
        lock = subprocess.check_output([str(python), '-m', 'pip', 'freeze'], env=env)
        (root/'requirements-installed.txt').write_bytes(lock)
    config = root/'worker.secret.json'
    if not config.exists():
        config.write_text(json.dumps(dict(worker_url=f'http://127.0.0.1:{args.port}',
            worker_key=secrets.token_urlsafe(32), storage_root=str(root), timeout_seconds=8,
            allow_demo_images=True, cpu_threads=2,camera_sources={}), indent=2), encoding='utf8')
    print(json.dumps(dict(python=str(python), config_file=str(config), installed=not args.skip_install)))

if __name__ == '__main__':
    main()
