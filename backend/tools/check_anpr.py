"""Run ANPR regressions against independently created, retained test databases."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--owner-file',type=Path,required=True)
    p.add_argument('--runtime-file',type=Path,required=True)
    p.add_argument('--junit',type=Path,required=True)
    p.add_argument('--baseline',action='store_true')
    args=p.parse_args()
    if not args.owner_file.is_file() or not args.runtime_file.is_file():p.error('Explicit test credential files required')
    env=dict(os.environ,SPV3_RECOVERY_OWNER_FILE=str(args.owner_file.resolve()),SPV3_RECOVERY_RUNTIME_FILE=str(args.runtime_file.resolve()),PYTHONDONTWRITEBYTECODE='1')
    root=Path(__file__).resolve().parents[2]
    env['PYTHONPATH']=str(root/'backend')
    tests=['backend/tests_v3/test_anpr.py','backend/tests_v3/test_anpr_api.py']
    if args.baseline:tests+=['backend/tests_v3/test_gate_recovery.py','backend/tests_v3/test_exit_recovery.py','backend/tests_v3/test_extension_departure_context.py','backend/tests_v3/test_extension_wire.py','backend/tests_v3/test_units.py']
    raise SystemExit(subprocess.call([sys.executable,'-B','-m','pytest',*tests,
        '-q','-p','no:cacheprovider','--junitxml='+str(args.junit)],env=env,cwd=root))

if __name__=='__main__':main()
