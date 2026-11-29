"""Run unchanged v1 tests with MQTT/network disabled and local evidence."""
from pathlib import Path
import os, socket, sys
R=Path(__file__).resolve().parents[2]
E=R/'docs/v3/p02-fix01/evidence/current'
os.environ.update(SMART_PARKING_MQTT_ENABLED='false',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1')
sys.path.insert(0,str(R/'backend'))
original=socket.socket.connect
def guarded(sock,address):
    if isinstance(address,tuple) and address[0] not in ('127.0.0.1','localhost','::1'):
        raise RuntimeError('External network disabled in v1 regression')
    return original(sock,address)
socket.socket.connect=guarded
import pytest
sys.exit(pytest.main(['tests','-q','-p','no:cacheprovider','--basetemp',str(E/'v1-temp'),'--junitxml',str(E/'v1.xml')]))
