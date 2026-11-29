"""RC2 Python producer model. Explicit passage/sensor controls; ACK never implies passage."""
from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import threading
from uuid import uuid4
from .mqtt_wire import PREFIX,DEVICE,SLOTS,GATES,canonical,decode

def utc():return datetime.now(timezone.utc)

class Simulator:
    def __init__(self,publish,clock=utc):
        self.publish=publish;self.clock=clock;self.lock=threading.RLock()
        self.boot_id=str(uuid4());self.connection_id=str(uuid4());self.seq=0
        self.run_id=None;self.mode_epoch=None;self.connected=True;self.seen={}
        self.slots={slot:False for slot in SLOTS}
        self.gates={gate:{'gate_id':gate,'status':'CLOSED','passage':'CLEAR','active_command_id':None} for gate in GATES}
        self.opens={};self.ack_loss=set()
        # Local software safety observations; deliberately absent from RC2 wire.
        self.safety_zone={gate:'CLEAR' for gate in GATES}

    def safety(self,gate,state):
        if gate not in GATES or state not in ('CLEAR','BLOCKED','UNKNOWN'):raise ValueError('INVALID_SAFETY_SENSOR')
        with self.lock:self.safety_zone[gate]=state

    def sensor_view(self):
        with self.lock:
            return {gate:dict(vehicle='UNKNOWN' if not self.connected else 'DETECTED' if value['passage']=='ENTERED' else 'CLEAR',
                safety_zone=self.safety_zone[gate] if self.connected else 'UNKNOWN',servo=value['status']) for gate,value in self.gates.items()}

    def refresh_slots(self):
        # Periodic observation only: never attach an old command/session and
        # never reconstruct a missed parking transition from a refresh.
        with self.lock:
            if not self.connected or self.run_id is None:return
            for slot,occupied in self.slots.items():self.slot(slot,occupied)

    def envelope(self,scoped=True):
        self.seq+=1
        value=dict(schema_version='3.0',event_id=str(uuid4()),device_id=DEVICE,
                   boot_id=self.boot_id,connection_id=self.connection_id,seq=self.seq)
        if scoped:
            if self.run_id is None:raise ValueError('NOT_SYNCHRONIZED')
            value.update(run_id=self.run_id,mode_epoch=self.mode_epoch)
        return value

    def emit(self,suffix,value):
        if not self.connected:raise ValueError('OFFLINE')
        topic=PREFIX+'/'+suffix;payload=canonical(value).encode()
        decode(topic,payload)
        self.publish(topic,payload,1,False)
        return topic,payload

    def heartbeat(self):
        with self.lock:
            return self.emit('devices/'+DEVICE+'/heartbeat',dict(self.envelope(False),status='online',uptime_ms=0))

    def resync(self,value):
        with self.lock:
            if (value['target_boot_id'],value['target_connection_id'])!=(self.boot_id,self.connection_id):return False
            self.run_id=value['run_id'];self.mode_epoch=value['mode_epoch']
            self.emit('devices/'+DEVICE+'/snapshot',dict(self.envelope(),resync_id=value['resync_id'],
                slots=[dict(slot_id=k,occupied=v) for k,v in self.slots.items()],gates=deepcopy(list(self.gates.values()))))
            return True

    def command(self,value):
        with self.lock:
            if not self.connected or self.run_id is None:return 'UNTRUSTED'
            if (value['target_boot_id'],value['target_connection_id'],value['run_id'],value['mode_epoch'])!=(self.boot_id,self.connection_id,self.run_id,self.mode_epoch):return 'WRONG_CONTEXT'
            digest=hashlib.sha256(canonical(value).encode()).hexdigest();cid=value['command_id']
            if cid in self.seen:return 'DUPLICATE' if self.seen[cid]==digest else 'CONFLICT'
            if self.clock()>=datetime.fromisoformat(value['expires_at'].replace('Z','+00:00')):return 'EXPIRED'
            gate=self.gates[value['gate_id']]
            if value['action']=='CLOSE' and (gate['passage']!='CLEAR' or self.safety_zone[value['gate_id']]!='CLEAR'):return 'NOT_CLEAR'
            self.seen[cid]=digest
            gate['status']='OPEN' if value['action']=='OPEN' else 'CLOSED'
            gate['active_command_id']=cid if value['action']=='OPEN' else None
            if value['action']=='OPEN':self.opens[value['gate_id']]=deepcopy(value)
            if value['gate_id'] not in self.ack_loss:
                self.emit('gates/'+value['gate_id']+'/ack',dict(self.envelope(),gate_id=value['gate_id'],
                    session_id=value['session_id'],command_id=cid,status='OPENED' if value['action']=='OPEN' else 'CLOSED',error_code=None))
            return 'APPLIED'

    def passage(self,gate,status):
        with self.lock:
            opened=self.opens[gate]
            if self.gates[gate]['status']!='OPEN':raise ValueError('GATE_NOT_OPEN')
            self.gates[gate]['passage']='ENTERED' if status=='ENTERED' else 'CLEAR'
            return self.emit('gates/'+gate+'/passage',dict(self.envelope(),gate_id=gate,
                session_id=opened['session_id'],command_id=opened['command_id'],status=status))

    def slot(self,slot,occupied,gate=None):
        with self.lock:
            self.slots[slot]=occupied;context=self.opens.get(gate,{})
            return self.emit('devices/'+DEVICE+'/slots/'+slot+'/state',dict(self.envelope(),slot_id=slot,occupied=occupied,
                session_id=context.get('session_id'),command_id=context.get('command_id')))

    def reconnect(self):
        with self.lock:
            self.connection_id=str(uuid4());self.run_id=None;self.mode_epoch=None;self.connected=True
            # Same boot keeps seq/dedup and physical observations; no actuation.
            return self.heartbeat()

    def offline(self):
        with self.lock:
            value=dict(schema_version='3.0',event_id=str(uuid4()),device_id=DEVICE,
                       boot_id=self.boot_id,connection_id=self.connection_id,status='offline')
            result=self.emit('devices/'+DEVICE+'/status',value);self.connected=False;return result
