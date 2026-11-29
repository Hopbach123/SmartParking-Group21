"""Run with SPV3_CONFIG pointing to an external private JSON configuration."""
import json,os
from pathlib import Path
from .api import create_app
from .mqtt_config import load_mqtt
def factory():
 path=Path(os.environ['SPV3_CONFIG'])
 settings=json.loads(path.read_text(encoding='utf-8-sig'))
 settings.update(load_mqtt(settings).settings())
 return create_app(settings)
