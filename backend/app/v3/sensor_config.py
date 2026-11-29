"""Software-only sensor profile; RC2 timing/identities cannot be overridden."""
import json
from pathlib import Path

def load_sensor_profile(path=None):
    path=Path(path) if path else Path(__file__).resolve().parents[3]/'device/v3-support/sensors.json'
    value=json.loads(path.read_text(encoding='utf-8'))
    expected=dict(device_id='esp32-01',slots=['P01','P02','P03','P04'],gates=['ENTRY','EXIT'],hardware_enabled=False,
        heartbeat_seconds=10,observation_refresh_seconds=10,device_freshness_seconds=30,mqtt_keepalive_seconds=10)
    if any(type(value.get(key)) is not type(item) or value[key]!=item for key,item in expected.items()):
        raise ValueError('SENSOR_PROFILE_MUST_MATCH_RC2_SIMULATION')
    return value
