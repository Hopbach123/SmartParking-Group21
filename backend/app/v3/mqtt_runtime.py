"""Paho v2 transport, one PostgreSQL advisory lease per test database.

There is deliberately no reconnect actuator replay and no network I/O within
the database transaction that marks an outbox attempt.
"""
import logging
import threading
import time
import random
from datetime import datetime,timezone
from uuid import uuid4,UUID
import paho.mqtt.client as mqtt
from sqlalchemy import text
from .mqtt_wire import PREFIX,DEVICE,canonical,decode
from .ingestion import Ingestion
from .repository import Repository
from .simulator import Simulator
from .sensor_config import load_sensor_profile
from .extension import Extension,available
from .extension_wire import PREFIX as EXT_PREFIX
from .mqtt_config import MQTTConfig
from .gate_recovery import GateRecovery
from .gate_recovery_wire import PREFIX as RECOVERY_PREFIX, EXIT_PREFIX as EXIT_RECOVERY_PREFIX, prefix_for

class BackendTransport:
    def __init__(self,database,host,port,username,password,*,tls=False,ca_file=None,client_id=None,public_demo=False):
        config=MQTTConfig(host,port,username,password,tls,ca_file,client_id,public_demo)
        self.database=database;self.ingestion=Ingestion(database);self.repo=Repository(database);self.extension=Extension(database);self.extension_enabled=False
        self.recovery=GateRecovery(self.extension);self.recovery_enabled=False
        self.host=config.host;self.port=config.port;self.connected=threading.Event();self.stopped=threading.Event()
        self.errors=[];self.lease=None
        self.subscription_id=None;self.invalid_messages=0
        self.started=False;self.dispatch_lock=threading.Lock();self.before_publish_entry=None
        self.database.on_ownership_lost=self._lost
        self.client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id=config.client_id or 'spv3-backend-'+str(uuid4()),clean_session=True,reconnect_on_failure=False)
        if config.tls:self.client.tls_set_context(config.ssl_context())
        if username:self.client.username_pw_set(username,password)
        self.client.on_connect=self._connect;self.client.on_disconnect=self._disconnect
        self.client.on_subscribe=self._subscribed;self.client.on_message=self._message

    @staticmethod
    def _report_failure(stage, error):
        # Never log exception text/SQL parameters, payloads or credentials.
        cause=getattr(error, 'orig', error)
        state=getattr(cause, 'sqlstate', None)
        state=state if isinstance(state,str) and len(state)==5 and state.isalnum() else '-'
        constraint=getattr(getattr(cause,'diag',None),'constraint_name',None)
        if not isinstance(constraint,str) or len(constraint)>63 or not constraint.isidentifier():
            constraint='-'
        frames=[];trace=error.__traceback__
        while trace:
            code=trace.tb_frame.f_code
            frames.append('%s:%s' % (code.co_name,trace.tb_lineno))
            trace=trace.tb_next
        logging.getLogger(__name__).error(
            'MQTT_RUNTIME_FAILURE stage=%s type=%s sqlstate=%s constraint=%s frames=%s',
            stage,type(error).__name__,state,constraint,' > '.join(frames[-8:]))

    def _connect(self,client,userdata,flags,reason,properties):
        if self.stopped.is_set() or self.database.ownership_state!='ACTIVE':client.disconnect();return
        if reason.is_failure:self.errors.append('BROKER_AUTH_FAILED');return
        topics=[PREFIX+'/devices/'+DEVICE+'/'+suffix for suffix in ['heartbeat','status','snapshot','slots/+/state']]
        topics += [PREFIX+'/gates/'+gate+'/'+suffix for gate in ['ENTRY','EXIT'] for suffix in ['ack','passage']]
        if self.extension_enabled:topics.append(EXT_PREFIX+'/readers/+/events')
        if self.recovery_enabled:topics.extend(prefix+'/gates/+/'+suffix for prefix in [RECOVERY_PREFIX,EXIT_RECOVERY_PREFIX] for suffix in ['observation','ack'])
        result,self.subscription_id=client.subscribe([(topic,1) for topic in topics])
        if result!=mqtt.MQTT_ERR_SUCCESS:
            self.errors.append('BROKER_SUBSCRIBE_FAILED');client.disconnect()

    def _subscribed(self,client,userdata,mid,reasons,properties):
        if mid!=self.subscription_id or self.stopped.is_set() or self.database.ownership_state!='ACTIVE':return
        if not reasons or any(reason.is_failure or reason.value!=1 for reason in reasons):
            self.errors.append('BROKER_QOS_OR_ACL_DENIED');client.disconnect();return
        self.connected.set()

    def _disconnect(self,*args):
        self.connected.clear()
        if not self.stopped.is_set():
            try:self.repo.restart_recover()
            except Exception as error:
                self._report_failure('disconnect_recovery',error)
                self.errors.append('DISCONNECT_RECOVERY_FAILED')
            self.database.lose_ownership()

    def _lost(self):
        if 'WRITER_LOST' not in self.errors:self.errors.append('WRITER_LOST')
        self.stopped.set();self.connected.clear()
        # Do not attempt stale recovery writes on pooled connections. The next
        # valid owner applies RC2 restart recovery before any new dispatch.
        self.client.disconnect()

    def _message(self,client,userdata,message):
        if self.stopped.is_set() or self.database.ownership_state!='ACTIVE':return
        try:
            if message.topic.startswith((RECOVERY_PREFIX+'/',EXIT_RECOVERY_PREFIX+'/')):
                rid=self.recovery.receive(message.topic,message.payload,message.retain,message.qos)
                if rid:self.dispatch_recovery(rid)
                return
            if message.topic.startswith(EXT_PREFIX+'/'):
                self.extension.receive(message.topic,message.payload,message.retain,message.qos);return
            result=self.ingestion.receive(message.topic,message.payload,retained=message.retain,qos=message.qos)
            if result['resync']:
                client.publish(PREFIX+'/devices/'+DEVICE+'/resync_request',canonical(result['resync']),qos=1,retain=False)
            for cid in result.get('commands',[]):self.dispatch(UUID(cid))
        except ValueError:
            self.invalid_messages+=1
        except Exception as error:
            self._report_failure('ingestion',error)
            self.errors.append('INGESTION_FAILED')
            self.database.lose_ownership()

    def start(self):
        if self.started or self.stopped.is_set():raise RuntimeError('V3_OWNER_CANNOT_RESTART')
        self.started=True
        self.lease=self.database.acquire_ownership()
        self.repo.restart_recover()
        with self.database.transaction() as s:
            self.extension_enabled=available(s);self.recovery_enabled=self.recovery.available(s)
        if self.recovery_enabled:self.recovery.watchdog(restart=True)
        try:
            self.client.connect(self.host,self.port,keepalive=10);self.client.loop_start()
            # Initial remote CONNACK may be slow. This bounds startup only;
            # freshness, command deadlines and LOST fencing remain unchanged.
            if not self.connected.wait(20):raise RuntimeError('BROKER_CONNECT_TIMEOUT')
        except Exception:self.close();raise
        self.thread=threading.Thread(target=self._watchdog,daemon=True);self.thread.start()

    def _watchdog(self):
        while not self.stopped.wait(.5):
            stage='watchdog_ownership'
            try:
                self.database.verify_ownership()
                stage='watchdog_ingestion'
                self.ingestion.watchdog()
                if self.recovery_enabled:
                    stage='watchdog_gate_recovery';self.recovery.watchdog()
                if self.extension_enabled:
                    stage='watchdog_extension'
                    self.extension.watchdog()
            except Exception as error:
                self._report_failure(stage,error)
                self.errors.append('WATCHDOG_FAILED');self.database.lose_ownership()

    def dispatch(self,command_id):
        if not self.connected.is_set() or self.errors:return False
        with self.dispatch_lock:
            try:
                payload=self.repo.claim_outbox(command_id)
                if payload is None:return False
                topic=PREFIX+'/gates/'+payload['gate_id']+'/command'
                decode(topic,canonical(payload).encode(),outbound=True)
                # Test instrumentation is before entry; a queued/paused attempt
                # must pass fresh authority and deadline checks after it resumes.
                if self.before_publish_entry:self.before_publish_entry()
                self.database.verify_ownership()
                if self.stopped.is_set() or not self.connected.is_set():return False
                # One-use, current-generation entry authorization, serialized
                # with owner takeover by the leased PostgreSQL session.
                with self.database.transaction() as s:
                    entered=s.scalar(text('select sp_v3.enter_publish(:cid)'),{'cid':command_id})
                if entered is None:return False
                entry=time.monotonic()
                if self.stopped.is_set() or not self.connected.is_set() or self.database.ownership_state!='ACTIVE':return False
                if datetime.now(timezone.utc)>=datetime.fromisoformat(entered['expires_at'].replace('Z','+00:00')):return False
                if time.monotonic()-entry>.1:return False
                # Synchronous publish entry; no application queue, retry or DB
                # transaction over network. Loss from this point can be ambiguous
                # (including the final cancellation-check-to-call race).
                result=self.client.publish(topic,canonical(entered),qos=1,retain=False)
                return result.rc==mqtt.MQTT_ERR_SUCCESS
            except Exception as error:
                self._report_failure('dispatch',error)
                self.database.lose_ownership()
                return False

    def dispatch_recovery(self,recovery_id,probe=False):
        if not self.connected.is_set() or self.errors or not self.recovery_enabled:return False
        with self.dispatch_lock:
            try:
                payload=self.recovery.probe(recovery_id) if probe else self.recovery.claim(recovery_id)
                if payload is None:return False
                if self.before_publish_entry:self.before_publish_entry()
                self.database.verify_ownership()
                if self.stopped.is_set() or not self.connected.is_set():return False
                if not probe:
                    payload=self.recovery.claim(recovery_id,enter=True)
                    if payload is None:return False
                entry=time.monotonic()
                if self.stopped.is_set() or self.database.ownership_state!='ACTIVE' or not self.connected.is_set():return False
                if datetime.now(timezone.utc)>=datetime.fromisoformat(payload['expires_at'].replace('Z','+00:00')):return False
                if time.monotonic()-entry>.1:return False
                suffix='check' if probe else 'close'
                result=self.client.publish(prefix_for(payload['schema_version'])+'/gates/'+payload['gate_id']+'/'+suffix,canonical(payload),qos=1,retain=False)
                return result.rc==mqtt.MQTT_ERR_SUCCESS
            except Exception as error:
                self._report_failure('recovery_dispatch',error);self.database.lose_ownership();return False

    def close(self):
        self.stopped.set();self.client.disconnect();self.client.loop_stop()
        self.database.release_ownership();self.lease=None;self.connected.clear()

class SimulatorTransport:
    def __init__(self,host,port,username,password,*,auto_drive=False,sensor_profile=None):
        if host not in ('127.0.0.1','localhost','::1'):raise ValueError('Test transport requires loopback')
        self.host=host;self.port=port;self.connected=threading.Event();self.stopped=threading.Event();self.errors=[]
        self.auto_drive=auto_drive
        self.sensor_profile=load_sensor_profile(sensor_profile)
        self.started=False;self.reconnect_attempts=0
        self.lifecycle_lock=threading.RLock()
        self.telemetry_enabled=threading.Event();self.telemetry_enabled.set()
        self.slot_refresh_enabled=threading.Event();self.slot_refresh_enabled.set()
        self.sim=Simulator(self._publish)
        self.client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='spv3-simulator-'+str(uuid4()),reconnect_on_failure=False)
        self.client.username_pw_set(username,password)
        offline=dict(schema_version='3.0',event_id=str(uuid4()),device_id=DEVICE,
            boot_id=self.sim.boot_id,connection_id=self.sim.connection_id,status='offline')
        self.client.will_set(PREFIX+'/devices/'+DEVICE+'/status',canonical(offline),qos=1,retain=False)
        self.client.on_connect=self._connect;self.client.on_message=self._message;self.client.on_disconnect=self._disconnect

    def _disconnect(self,*args):
        self.connected.clear()
        with self.sim.lock:self.sim.connected=False;self.sim.run_id=None;self.sim.mode_epoch=None

    def _publish(self,topic,payload,qos,retain):return self.client.publish(topic,payload,qos=qos,retain=retain)
    def _connect(self,client,userdata,flags,reason,properties):
        if self.stopped.is_set():client.disconnect();return
        if reason.is_failure:self.errors.append('BROKER_AUTH_FAILED');return
        client.subscribe([(PREFIX+'/devices/'+DEVICE+'/resync_request',1),*[ (PREFIX+'/gates/'+g+'/command',1) for g in ['ENTRY','EXIT']]])
        with self.sim.lock:self.sim.connected=True
        self.connected.set();self.sim.heartbeat()
    def _message(self,client,userdata,message):
        try:
            value=decode(message.topic,message.payload,retained=message.retain,qos=message.qos,outbound=True)
            if message.topic.endswith('/resync_request'):self.sim.resync(value)
            else:
                outcome=self.sim.command(value)
                if self.auto_drive and outcome=='APPLIED' and value['action']=='OPEN':
                    threading.Thread(target=self._drive,args=(value,self.sim.connection_id),daemon=True).start()
        except Exception:self.errors.append('SIMULATOR_MESSAGE_FAILED')
    def _drive(self,value,connection_id):
        try:
            if self.stopped.wait(.4):return
            with self.sim.lock:
                if not self.sim.connected or self.sim.connection_id!=connection_id or self.sim.run_id!=value['run_id'] or self.sim.mode_epoch!=value['mode_epoch']:return
                self.sim.passage(value['gate_id'],'ENTERED')
            if self.stopped.wait(.4):return
            with self.sim.lock:
                if not self.sim.connected or self.sim.connection_id!=connection_id or self.sim.run_id!=value['run_id'] or self.sim.mode_epoch!=value['mode_epoch']:return
                self.sim.passage(value['gate_id'],'CLEARED')
            if self.stopped.wait(.4):return
            with self.sim.lock:
                if not self.sim.connected or self.sim.connection_id!=connection_id or self.sim.run_id!=value['run_id'] or self.sim.mode_epoch!=value['mode_epoch']:return
                self.sim.slot(value['slot_id'],value['gate_id']=='ENTRY',value['gate_id'])
        except Exception:self.errors.append('PASSAGE_SIMULATION_FAILED')
    def start(self):
        if self.started or self.stopped.is_set():raise RuntimeError('SIMULATOR_CANNOT_START_TWICE')
        self.started=True
        self.client.connect(self.host,self.port,self.sensor_profile['mqtt_keepalive_seconds']);self.client.loop_start()
        if not self.connected.wait(5):self.close();raise RuntimeError('SIMULATOR_CONNECT_TIMEOUT')
        self.thread=threading.Thread(target=self._heartbeat,daemon=True);self.thread.start()
    def _heartbeat(self):
        failures=0
        while not self.stopped.is_set():
            if not self.connected.is_set():
                if failures>=8:
                    self.errors.append('SIMULATOR_RECONNECT_EXHAUSTED');self.stopped.set()
                    self.client.disconnect();self.client.loop_stop();return
                delay=min(30,2**min(failures,5))*random.uniform(1,1.2)
                if self.stopped.wait(delay):return
                try:
                    if not self._reconnect_once():return
                    if self.connected.wait(5):failures=0
                    else:failures+=1
                except Exception:failures+=1
                continue
            if self.stopped.wait(self.sensor_profile['heartbeat_seconds']):return
            if not self.telemetry_enabled.is_set():continue
            try:
                # Hold producer ordering across heartbeat/slot refresh to avoid
                # manufacturing sequence gaps with concurrent passage workers.
                with self.sim.lock:
                    self.sim.heartbeat()
                    if self.slot_refresh_enabled.is_set():self.sim.refresh_slots()
            except Exception:
                if self.connected.is_set():self.errors.append('HEARTBEAT_FAILED')
    def _reconnect_once(self):
        with self.lifecycle_lock:
            if self.stopped.is_set():return False
            self.client.loop_stop()
            with self.sim.lock:
                self.sim.connection_id=str(uuid4());self.sim.run_id=None;self.sim.mode_epoch=None
                offline=dict(schema_version='3.0',event_id=str(uuid4()),device_id=DEVICE,boot_id=self.sim.boot_id,connection_id=self.sim.connection_id,status='offline')
            self.client.will_set(PREFIX+'/devices/'+DEVICE+'/status',canonical(offline),qos=1,retain=False)
            if self.stopped.is_set():return False
            self.reconnect_attempts+=1;self.client.reconnect();self.client.loop_start()
            return True

    def close(self):
        self.stopped.set()
        with self.lifecycle_lock:
            if self.connected.is_set():
                try:self.sim.offline()
                except ValueError:pass
            self.client.disconnect();self.client.loop_stop();self.connected.clear()
        thread=getattr(self,'thread',None)
        if thread and thread is not threading.current_thread():thread.join(timeout=6)
