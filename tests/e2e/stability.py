"""Assess an actual recorder window; never synthesize missing samples."""
import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--observer', type=Path, required=True)
p.add_argument('--out', type=Path, required=True)
p.add_argument('--seconds', type=int, default=900)
a = p.parse_args()
parse = lambda value: datetime.fromisoformat(value.replace('Z', '+00:00'))
with (a.observer / 'sql.ndjson').open(encoding='utf8') as f:
    snapshots = [json.loads(line) for line in f]
online = [row for row in snapshots if row['data']['sp_v3.devices'][0]['state'] == 'ONLINE']
assert online, 'No ONLINE SQL observation'
start = parse(online[0]['at'])
end = start.timestamp() + a.seconds
window = [r for r in snapshots if start.timestamp() <= parse(r['at']).timestamp() <= end]
last = parse(snapshots[-1]['at'])
devices = [r['data']['sp_v3.devices'][0] for r in window]
boots = {d['boot_id'] for d in devices}
connections = {d['connection_id'] for d in devices}
events = {e['event_id']: e for r in window for e in r['data']['sp_v3.device_events']
          if start.timestamp() <= parse(e['received_at']).timestamp() <= end}
counts = Counter(e['outcome'] for e in events.values())
heartbeats = sorted(parse(e['received_at']).timestamp() for e in events.values()
                    if e['outcome'] == 'HEARTBEAT_ACCEPTED')
gaps = [b-a for a,b in zip(heartbeats, heartbeats[1:])]
all_online = all(d['state'] == 'ONLINE' for d in devices)
trusted = all(s['trusted'] for r in window for s in r['data']['sp_v3.parking_slots'])
bad = {k:v for k,v in counts.items() if k in ['SEQUENCE_GAP','EVENT_CONFLICT','OFFLINE','RETIRED_BOOT','WRONG_DEVICE_CONTEXT']}
result = dict(status='PASS' if last.timestamp()>=end and all_online and trusted and len(boots)==1
              and len(connections)==1 and not bad and gaps and max(gaps)<30 else 'FAIL',
              layer='WOKWI + READ_ONLY_POSTGRESQL + MQTT', start=start.isoformat(),
              requested_seconds=a.seconds, recorded_until=last.isoformat(),
              sql_samples=len(window), all_online=all_online, all_slot_samples_trusted=trusted,
              boot_contexts=len(boots), connection_contexts=len(connections),
              outcomes=counts, rejected_outcomes=bad,
              accepted_heartbeats=len(heartbeats), max_heartbeat_gap_seconds=max(gaps,default=None),
              limits='No firmware heap/queue counters are exposed on MQTT; memory and PUBACK details require Serial review. Not a hardware reliability certification.')
with a.out.open('x', encoding='utf8') as f:
    json.dump(result, f, indent=2)
print(json.dumps(result))
raise SystemExit(0 if result['status']=='PASS' else 1)
