"""Prepare/verify the local simulator. Never changes canonical device/v3 files."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parents[1]
CANONICAL = PROJECT.parent / 'v3'
BUILD = PROJECT / '.pio/build/esp32dev'
MANIFEST = BUILD / 'wokwi-source-manifest.json'


def inputs():
    paths = [CANONICAL / n for n in ('sketch.ino', 'diagram.json', 'libraries.txt')]
    paths += [PROJECT / n for n in ('platformio.ini', 'src/main.cpp', 'wokwi.toml', 'scripts/prepare_wokwi.py')]
    return {str(p.relative_to(ROOT)).replace('\\', '/'): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def validate():
    d = json.loads((CANONICAL / 'diagram.json').read_text(encoding='utf-8'))
    parts = d['parts']
    expected = {'board-esp32-devkit-c-v4': 1, 'board-mfrc522': 2, 'wokwi-servo': 2, 'wokwi-slide-switch': 10}
    for kind, count in expected.items():
        if sum(p['type'] == kind for p in parts) != count:
            raise ValueError('Unexpected component count: ' + kind)
    links = [set(c[:2]) for c in d['connections']]
    for reader, cs in [('rfid_entry', '16'), ('rfid_exit', '17')]:
        for signal, pin in [('SDA', cs), ('SCK', '25'), ('MOSI', '23'), ('MISO', 'VP'), ('RST', '4')]:
            if {reader + ':' + signal, 'esp:' + pin} not in links:
                raise ValueError('RFID wiring mismatch: ' + reader + '/' + signal)
    lib = (CANONICAL / 'libraries.txt').read_text()
    ini = (PROJECT / 'platformio.ini').read_text()
    for dependency in ('ArduinoJson@6.21.5', 'MFRC522@1.4.12'):
        if dependency not in lib or dependency not in ini:
            raise ValueError('Library manifest mismatch: ' + dependency)
    wrapper = (PROJECT / 'src/main.cpp').read_text()
    if '#include "../../v3/sketch.ino"' not in wrapper:
        raise ValueError('Build must include canonical sketch')


def prepare():
    validate()
    target = PROJECT / 'diagram.json'
    content = (CANONICAL / 'diagram.json').read_bytes()
    if target.exists() and target.read_bytes() != content:
        # Preserve accidental local edits before regenerating the derived file.
        backups = PROJECT / '.wokwi-backups'
        backups.mkdir(exist_ok=True)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        backup = backups / (digest + '.diagram.json')
        if not backup.exists():
            backup.write_bytes(target.read_bytes())
    if not target.exists() or target.read_bytes() != content:
        target.write_bytes(content)
    print('PREPARE PASS: canonical diagram synchronized; firmware/diagram sources unchanged')


def pio_command():
    executable = shutil.which('pio') or shutil.which('platformio')
    if executable:
        return [executable]
    home = Path.home() / '.platformio/penv'
    for candidate in (home / 'Scripts/platformio.exe', home / 'bin/platformio'):
        if candidate.is_file():
            return [str(candidate)]
    raise RuntimeError('PlatformIO not found. Install/initialize PlatformIO IDE first.')


def check_build():
    validate()
    if (PROJECT / 'diagram.json').read_bytes() != (CANONICAL / 'diagram.json').read_bytes():
        raise ValueError('Derived diagram differs: run Prepare or Build')
    manifest = json.loads(MANIFEST.read_text())
    if manifest['inputs'] != inputs():
        raise ValueError('Source changed after build: run Build ESP32')
    for name in ('firmware.bin', 'firmware.elf'):
        if hashlib.sha256((BUILD / name).read_bytes()).hexdigest() != manifest['artifacts'][name]:
            raise ValueError('Build artifact differs: ' + name)
    print('READY: source hashes and firmware/ELF match. Runtime/license/network still require verification.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'build', 'check'])
    args = parser.parse_args()
    if args.action == 'check':
        check_build()
        return 0
    prepare()
    if args.action == 'build':
        before = inputs()
        result = subprocess.run(pio_command() + ['run', '-d', str(PROJECT)], cwd=ROOT)
        if result.returncode:
            return result.returncode
        if before != inputs():
            raise ValueError('Source changed during build; rebuild before simulation')
        manifest = {'inputs': before, 'artifacts': {n: hashlib.sha256((BUILD / n).read_bytes()).hexdigest() for n in ('firmware.bin', 'firmware.elf')}}
        MANIFEST.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        check_build()
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print('NOT READY: ' + str(error), file=sys.stderr)
        sys.exit(1)
