"""Scoped automatic checks; never publishes MQTT or impersonates Wokwi."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--run', required=True)
    p.add_argument('--evidence', type=Path, required=True)
    a = p.parse_args()
    if not a.run.isalnum():
        p.error('run must be alphanumeric')
    out = a.evidence.resolve()
    out.mkdir(parents=True, exist_ok=False)
    summary = {'Wokwi_E2E': 'NOT_VERIFIED', 'Python_MQTT_producer': 'NOT_STARTED'}

    def stage(name, command, cwd=ROOT):
        with (out / (name + '.stdout.log')).open('w', encoding='utf-8') as stdout, (out / (name + '.stderr.log')).open('w', encoding='utf-8') as stderr:
            try:
                result = subprocess.run(command, cwd=cwd, stdout=stdout, stderr=stderr, timeout=180)
                record = {'command': command, 'exit_code': result.returncode, 'state': 'FINISHED'}
            except subprocess.TimeoutExpired:
                record = {'command': command, 'exit_code': None, 'state': 'TIMEOUT'}
        (out / (name + '-command.json')).write_text(json.dumps(record, indent=2), encoding='utf-8')
        summary[name] = record
        print(name, record['state'], record['exit_code'], flush=True)

    ports = {}
    for port in (55432, 58004, 5175):
        with socket.socket() as sock:
            sock.settimeout(3)
            ports[str(port)] = sock.connect_ex(('127.0.0.1', port)) == 0
    summary['ports'] = ports
    import paho.mqtt.client as mqtt
    connected = threading.Event()
    events = []
    started = time.monotonic()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='spv3-probe-' + str(uuid4()), reconnect_on_failure=False)
    def on_connect(client, userdata, flags, reason, properties):
        events.append({'event': 'CONNACK', 'seconds': round(time.monotonic() - started, 3), 'reason': str(reason)})
        if not reason.is_failure:
            connected.set()
    def on_disconnect(client, userdata, flags, reason, properties):
        events.append({'event': 'DISCONNECT', 'seconds': round(time.monotonic() - started, 3), 'reason': str(reason)})
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    try:
        client.connect_async('broker.hivemq.com', 1883, keepalive=10)
        client.loop_start()
        accepted = connected.wait(15)
        if accepted:
            time.sleep(10)
        summary['broker_probe'] = {'CONNACK': accepted, 'events_before_cleanup': list(events), 'seconds_observed': round(time.monotonic()-started, 3), 'publishes': 0, 'subscriptions': 0, 'Wokwi_connectivity': 'NOT_PROVEN'}
    except Exception as e:
        summary['broker_probe'] = {'error_type': type(e).__name__}
    finally:
        client.disconnect()
        client.loop_stop()
    (out / 'broker-probe.json').write_text(json.dumps(summary['broker_probe'], indent=2), encoding='utf-8')
    print('broker', json.dumps(summary['broker_probe']), flush=True)
    stage('units', [sys.executable, '-B', '-m', 'pytest', '-c', 'pytest-v3.ini', 'tests_v3/test_extension_wire.py', 'tests_v3/test_mqtt_remote_config.py', 'tests_v3/test_mqtt_wire_simulator.py', '-q', '--junitxml=' + str(out / 'units.xml')], ROOT / 'backend')
    if ports['55432']:
        stage('backend-flow', [sys.executable, '-B', str(ROOT / 'backend/tools/check_qr_rfid_extension.py'), '--run', a.run, '--evidence', str(out / 'backend-flow')])
    else:
        summary['backend-flow'] = {'state': 'BLOCKED', 'reason': 'PostgreSQL test port unavailable'}
    node = 'node.exe' if os.name == 'nt' else 'node'
    stage('frontend-build', [node, 'frontend/node_modules/vite/bin/vite.js', 'build', '--config', 'frontend/vite-public-demo.config.js'])
    stage('firmware-readiness', [sys.executable, '-B', 'device/v3-support/scripts/prepare_wokwi.py', 'check'])
    (out / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    failed = any(isinstance(v, dict) and 'state' in v and (v['state'] != 'FINISHED' or v.get('exit_code') != 0) for v in summary.values())
    broker = summary['broker_probe']
    return int(failed or not broker.get('CONNACK') or any(x['event']=='DISCONNECT' for x in broker.get('events_before_cleanup', [])))


if __name__ == '__main__':
    sys.exit(main())
