"""Explicit MQTT endpoint selection. No public or local fallback."""
import os
import ssl
from dataclasses import dataclass,field
from pathlib import Path

PUBLIC_BROKERS={'broker.hivemq.com','broker.emqx.io','test.mosquitto.org'}
LOOPBACK={'localhost','127.0.0.1','::1'}

def load_env_file(path):
    # Literal KEY=VALUE only; never execute shell substitutions from a secret file.
    for number,line in enumerate(Path(path).read_text(encoding='utf-8-sig').splitlines(),1):
        line=line.strip()
        if not line or line.startswith('#'):continue
        key,separator,value=line.partition('=');key=key.strip();value=value.strip()
        if not separator or not key.startswith('MQTT_') or not all(c.isalnum() or c=='_' for c in key):
            raise ValueError(f'Invalid MQTT env entry at line {number}')
        if value.startswith(('"',"'")):
            if len(value)<2 or value[-1]!=value[0]:raise ValueError(f'Invalid MQTT env quoting at line {number}')
            value=value[1:-1]
        os.environ[key]=value

def flag(value):
    if isinstance(value,bool):return value
    if value in ('true','1'):return True
    if value in ('false','0'):return False
    raise ValueError('MQTT_TLS must be true or false')

@dataclass(frozen=True)
class MQTTConfig:
    host:str
    port:int
    username:str=field(repr=False)
    password:str=field(repr=False)
    tls:bool=False
    ca_file:str|None=None
    client_id:str|None=None
    public_demo:bool=False

    def __post_init__(self):
        host=self.host.strip().lower().rstrip('.')
        object.__setattr__(self,'host',host)
        if not host or any(x in host for x in ('/','@',' ',':')) and host!='::1':raise ValueError('Invalid MQTT_HOST')
        if type(self.port) is not int or not 1<=self.port<=65535:raise ValueError('Invalid MQTT_PORT')
        if type(self.tls) is not bool:raise ValueError('Invalid MQTT_TLS')
        if type(self.public_demo) is not bool:raise ValueError('Invalid MQTT_PUBLIC_DEMO')
        if self.public_demo and (host!='broker.hivemq.com' or self.port!=1883 or self.tls or self.username or self.password):
            raise ValueError('Public demo must explicitly use anonymous broker.hivemq.com:1883 without private credentials')
        if host in PUBLIC_BROKERS and not self.public_demo:raise ValueError('Public shared MQTT broker requires explicit demo opt-in')
        if host not in LOOPBACK and not self.public_demo and (not self.tls or not self.username or not self.password):
            raise ValueError('Remote MQTT requires verified TLS and authenticated private test broker')
        if self.client_id and (not self.client_id.startswith('spv3-backend-') or len(self.client_id)>120):
            raise ValueError('MQTT_CLIENT_ID must use the spv3-backend- prefix')
        if self.ca_file and not Path(self.ca_file).is_file():raise ValueError('MQTT_CA_FILE does not exist')

    def ssl_context(self):
        context=ssl.create_default_context(cafile=self.ca_file)
        context.minimum_version=ssl.TLSVersion.TLSv1_2
        context.check_hostname=True;context.verify_mode=ssl.CERT_REQUIRED
        return context

    def settings(self):
        return dict(mqtt_host=self.host,mqtt_port=self.port,mqtt_user=self.username,mqtt_password=self.password,
                    mqtt_tls=self.tls,mqtt_ca_file=self.ca_file,mqtt_client_id=self.client_id,mqtt_public_demo=self.public_demo)

def load_mqtt(settings=None,environ=None,require_remote=False):
    source=dict(settings or {});env=os.environ if environ is None else environ
    names={'MQTT_HOST':'mqtt_host','MQTT_PORT':'mqtt_port','MQTT_TLS':'mqtt_tls','MQTT_USERNAME':'mqtt_user',
           'MQTT_PASSWORD':'mqtt_password','MQTT_CA_FILE':'mqtt_ca_file','MQTT_CLIENT_ID':'mqtt_client_id','MQTT_PUBLIC_DEMO':'mqtt_public_demo'}
    for key,dest in names.items():
        if key in env:source[dest]=env[key]
    config=MQTTConfig(host=source.get('mqtt_host',''),port=int(source.get('mqtt_port',8883)),
        username=source.get('mqtt_user',''),password=source.get('mqtt_password',''),tls=flag(source.get('mqtt_tls',False)),
        ca_file=source.get('mqtt_ca_file') or None,client_id=source.get('mqtt_client_id') or None,public_demo=flag(source.get('mqtt_public_demo',False)))
    if config.public_demo and (source.get('mode')!='SIMULATION' or source.get('environment')!='test'):
        raise ValueError('Public MQTT demo is allowed only in SIMULATION test environment')
    if require_remote and config.host in LOOPBACK:raise ValueError('Wokwi web launcher requires a private remote broker; no Gateway/local fallback')
    return config
