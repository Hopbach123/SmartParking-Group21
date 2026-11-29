import ssl
import pytest
from app.v3.mqtt_config import MQTTConfig,load_mqtt

def test_public_and_unauthenticated_or_unencrypted_remote_rejected():
    for host,tls,user,password in [('broker.hivemq.com',True,'u','p'),('private.invalid',False,'u','p'),('private.invalid',True,'','')]:
        with pytest.raises(ValueError):MQTTConfig(host,8883,user,password,tls)

def test_explicit_public_demo_is_scoped_to_test_simulation():
    env={'MQTT_HOST':'broker.hivemq.com','MQTT_PORT':'1883','MQTT_TLS':'false','MQTT_PUBLIC_DEMO':'true'}
    settings={'mode':'SIMULATION','environment':'test'}
    assert load_mqtt(settings,environ=env).public_demo
    for invalid in ({'mode':'LIVE','environment':'test'},{'mode':'SIMULATION','environment':'production'},{}):
        with pytest.raises(ValueError):load_mqtt(invalid,environ=env)
    with pytest.raises(ValueError):MQTTConfig('broker.hivemq.com',1883,'private-user','private-pass',False,public_demo=True)

def test_env_overrides_endpoint_without_fallback_or_secret_repr():
    config=load_mqtt({'mqtt_host':'127.0.0.1','mqtt_port':1883},environ={'MQTT_HOST':'private.invalid','MQTT_PORT':'8883','MQTT_TLS':'true','MQTT_USERNAME':'test-user','MQTT_PASSWORD':'not-a-real-secret'},require_remote=True)
    assert config.host=='private.invalid' and config.port==8883 and config.tls
    assert 'not-a-real-secret' not in repr(config) and 'test-user' not in repr(config)
    with pytest.raises(ValueError):load_mqtt(environ={},require_remote=True)
    with pytest.raises(ValueError):load_mqtt({'mqtt_host':'127.0.0.1','mqtt_port':1883},environ={},require_remote=True)

def test_tls_context_cannot_disable_certificate_or_hostname_verification():
    context=MQTTConfig('private.invalid',8883,'u','p',True).ssl_context()
    assert context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname
    assert context.minimum_version>=ssl.TLSVersion.TLSv1_2

def test_local_test_compatibility_and_distinct_backend_client_id():
    assert MQTTConfig('127.0.0.1',1883,'u','p').tls is False
    with pytest.raises(ValueError):MQTTConfig('private.invalid',8883,'u','p',True,client_id='legacy-v1')
    with pytest.raises(ValueError):MQTTConfig('private.invalid',8883,'u','p',True,ca_file='missing-ca.pem')

def test_transport_uses_verified_tls_and_disables_automatic_reconnect(monkeypatch):
    from app.v3 import mqtt_runtime
    calls={}
    class Client:
        def __init__(self,*args,**kwargs):calls.update(kwargs)
        def tls_set_context(self,context):calls['tls']=context
        def username_pw_set(self,*args):pass
    monkeypatch.setattr(mqtt_runtime.mqtt,'Client',Client)
    class DB:pass
    transport=mqtt_runtime.BackendTransport(DB(),'private.invalid',8883,'u','p',tls=True)
    assert calls['client_id'].startswith('spv3-backend-')
    assert calls['reconnect_on_failure'] is False and calls['clean_session'] is True
    assert calls['tls'].check_hostname
    assert not transport.started
