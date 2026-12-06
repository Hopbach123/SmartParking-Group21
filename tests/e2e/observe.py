"""Read-only PostgreSQL/MQTT recorder. Never publishes device evidence."""
import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt
import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url
from observation_io import replace_snapshot


def clean(value):
    if isinstance(value, dict):
        return {k: ('[REDACTED]' if re.search(r'password|secret|token|salt|uid_digest', k, re.I)
                    else clean(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--owner-file', type=Path, required=True,
                        help='Metadata-only cluster identity/migration verification; never used for workload queries')
    parser.add_argument('--seconds', type=int, default=7200)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    private = Path(tempfile.gettempdir()) / ('spv3-demo-' + args.run)
    config = json.loads((private / 'backend.secret.json').read_bytes())
    url = make_url(config['database_url'])
    assert url.host == '127.0.0.1' and url.port == 55432
    assert url.database == 'spv3_test_wokwi_' + args.run
    mqtt_log = (args.out / 'mqtt.ndjson').open('x', encoding='utf8', buffering=1)
    sql_log = (args.out / 'sql.ndjson').open('x', encoding='utf8', buffering=1)
    errors = []
    connected = False

    def on_connect(client, userdata, flags, reason_code, properties):
        nonlocal connected
        connected = not reason_code.is_failure
        mqtt_log.write(json.dumps(dict(at=datetime.now(timezone.utc).isoformat(),
                                      event='CONNECT', reason=str(reason_code))) + '\n')
        if connected:
            client.subscribe('smartparking/group21/v3/#', qos=1)

    def on_message(client, userdata, message):
        try:
            payload = clean(json.loads(message.payload))
        except Exception:
            payload = dict(sha256=hashlib.sha256(message.payload).hexdigest(), bytes=len(message.payload))
        mqtt_log.write(json.dumps(dict(at=datetime.now(timezone.utc).isoformat(), topic=message.topic,
                                      qos=message.qos, retain=message.retain, payload=payload), default=str) + '\n')

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='spv3-e2e-observe-' + args.run[-15:])
    client.on_connect = on_connect
    client.on_message = on_message
    # This test recorder observes the explicitly approved anonymous public demo broker.
    client.connect('broker.hivemq.com', 1883, 30)
    client.loop_start()
    selected = {
        'sp_v3': ['runtime_state', 'devices', 'parking_slots', 'parking_sessions', 'slot_reservations',
                  'gate_devices', 'gate_commands', 'session_evidence', 'outbox', 'alerts', 'audit_logs',
                  'device_events', 'cards'],
        'sp_v3_ext': ['arrivals', 'reader_events', 'reader_bindings', 'rfid_bindings',
                      'pool_cards', 'pool_assignments', 'card_assignments', 'card_actions', 'slot_departures',
                      'enrollments', 'session_reviews', 'exit_verifications', 'slot_moves', 'recovery_reviews', 'pool_intakes',
                      'gate_recoveries','gate_recovery_events','anpr_recognitions'],
    }
    try:
        owner = json.loads(args.owner_file.read_text(encoding='utf-8-sig'))
        assert owner['host'] == '127.0.0.1' and owner['port'] == 55432
        with psycopg.connect(**{**owner, 'dbname': url.database},
                              options='-c default_transaction_read_only=on', autocommit=True) as metadata:
            actual_directory = metadata.execute("select current_setting('data_directory')").fetchone()[0]
            assert Path(actual_directory).resolve() == (args.owner_file.parent / 'host-pgdata').resolve()
            migration = metadata.execute('select version_num from public.alembic_version').fetchone()[0]
        with psycopg.connect(host=url.host, port=url.port, dbname=url.database, user=url.username,
                              password=url.password, options='-c default_transaction_read_only=on',
                              autocommit=True) as db:
            identity = db.execute("select current_database(),session_user,current_user,inet_server_port(),"
                                  "current_setting('transaction_read_only'),version()").fetchone()
            assert identity[1:3] == ('sp_v3_app', 'sp_v3_app') and identity[3:5] == (55432, 'on')
            tables = db.execute("select table_schema,table_name from information_schema.tables "
                                "where table_schema in ('sp_v3','sp_v3_ext')").fetchall()
            watched = [(s, t) for s, t in tables if t in selected[s]]
            (args.out / 'preflight.json').write_text(json.dumps(dict(
                at=datetime.now(timezone.utc).isoformat(), run=args.run, identity=identity,
                migration=migration, data_directory=actual_directory,
                tables=watched, git_head=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
                branch=subprocess.check_output(['git', 'branch', '--show-current'], text=True).strip(),
                runtime_write_access=False, mqtt_publish_calls=False,
            ), default=str, indent=2), encoding='utf8')
            previous = None
            until = time.monotonic() + args.seconds
            while time.monotonic() < until and not (args.out / 'stop.flag').exists():
                snapshot = {}
                with db.transaction():
                    db.execute('set transaction isolation level repeatable read read only')
                    for schema, table in watched:
                        # Keep the live polling payload bounded. The MQTT journal
                        # is complete; SQL live event/audit windows retain the
                        # latest 200 rows and each change is journaled separately.
                        order = 'received_at' if table in ['device_events','reader_events','audit_logs'] else None
                        if order:
                            query = sql.SQL('select coalesce(jsonb_agg(to_jsonb(t)),\'[]\') from '
                                            '(select * from {}.{} order by {} desc limit 200) t').format(
                                sql.Identifier(schema), sql.Identifier(table), sql.Identifier(order))
                        else:
                            query = sql.SQL('select coalesce(jsonb_agg(to_jsonb(t)),\'[]\') from {}.{} t').format(
                                sql.Identifier(schema), sql.Identifier(table))
                        snapshot[schema + '.' + table] = clean(db.execute(query).fetchone()[0])
                content = json.dumps(snapshot, sort_keys=True, default=str)
                row = dict(at=datetime.now(timezone.utc).isoformat(), mqtt_connected=connected, data=snapshot)
                # Windows readers may hold the destination briefly without
                # delete sharing. Retry this bounded file replacement; the
                # snapshot retains its original timestamp so stale data cannot
                # masquerade as a fresh DB observation.
                replace_snapshot(args.out, row)
                if content != previous:
                    sql_log.write(json.dumps(row, default=str) + '\n')
                    previous = content
                time.sleep(.25)
    except Exception as error:
        errors.append(dict(type=type(error).__name__, message=str(error)))
        raise
    finally:
        client.disconnect()
        client.loop_stop()
        mqtt_log.close()
        sql_log.close()
        (args.out / 'result.json').write_text(json.dumps(dict(
            status='FAIL' if errors else 'FINISHED', errors=errors,
            finished_at=datetime.now(timezone.utc).isoformat()), indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
