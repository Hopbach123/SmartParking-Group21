"""ANPR orchestration: short leased transactions around independent image work."""
from contextlib import contextmanager
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
from uuid import UUID,uuid4
from sqlalchemy import text,select
from .extension import Extension,ExtensionError,context,encoded,one,execute
from .models import Device,RuntimeState,GateDevice,AuditLog,IdempotencyRecord
from .repository import Repository,Result,fingerprint,canonical_plate

class Anpr:
    def __init__(self,extension,storage_root,*,allow_demo_image_reuse=False):
        self.extension=extension
        self.db=extension.db
        self.allow_demo_image_reuse=allow_demo_image_reuse is True
        self.images=Path(storage_root).resolve()/'images'
        self.images.mkdir(parents=True,exist_ok=True)

    def _current(self,s,row,bound=False):
        return bool(s.scalar(text('select sp_v3_ext.anpr_current(j,:bound) from sp_v3_ext.anpr_recognitions j where recognition_id=:id'),{'id':row['recognition_id'],'bound':bound}))

    def start(self,actor,request_id,aid,source,image,*,recover=False,captured_at=None,expected_context=None,request_fingerprint=None):
        sha=hashlib.sha256(image).hexdigest()
        h=request_fingerprint or fingerprint(dict(arrival=str(aid),source=source,image_sha256=sha,recover=recover))
        with self.db.transaction() as s:
            self.extension.control(s);Repository(self.db)._actor(s,actor)
            prior=one(s,'select * from sp_v3_ext.anpr_recognitions where actor_id=:actor and request_id=:rid',actor=actor,rid=request_id)
            if prior:
                if prior['request_hash']!=h:raise ExtensionError('IDEMPOTENCY_CONFLICT')
                return dict(prior),False
            a=one(s,'select * from sp_v3_ext.arrivals where arrival_id=:id for update',id=aid)
            now=s.scalar(text('select clock_timestamp()'))
            if not a or a['state'] not in ('WAITING_CREDENTIAL','READY_FOR_REVIEW') or not a['present'] or a['expires_at']<=now:
                raise ExtensionError('ARRIVAL_NOT_CURRENT')
            if expected_context is not None and a['context']!=expected_context:raise ExtensionError('ARRIVAL_NOT_CURRENT')
            # Reusing pixels in an explicitly enabled upload demo still creates
            # a fresh arrival-bound job. Recognition IDs/context/expiry and RFID
            # identity are never reused. Camera captures retain the replay guard.
            demo_reuse=self.allow_demo_image_reuse and source in ('IMAGE_UPLOAD','SIMULATED_IMAGE')
            if not demo_reuse and one(s,"select 1 from sp_v3_ext.anpr_recognitions where image_sha256=:sha and arrival_id<>:aid and state in ('READY','CONSUMED')",sha=sha,aid=aid):
                raise ExtensionError('IMAGE_ALREADY_USED_FOR_OTHER_ARRIVAL')
            rid=uuid4()
            execute(s,"""insert into sp_v3_ext.anpr_recognitions
                (recognition_id,request_id,actor_id,request_hash,arrival_id,gate_id,arrival_generation,context,arrival_revision,
                 image_source,image_sha256,received_at,captured_at,requested_at,expires_at,state)
                values(:id,:request,:actor,:hash,:arrival,:gate,:gen,cast(:context as jsonb),:revision,
                 :source,:sha,:now,:captured,:now,:expires,'PROCESSING')""",
                id=rid,request=request_id,actor=actor,hash=h,arrival=aid,gate=a['gate_id'],gen=a['generation'],
                context=encoded(a['context']),revision=a['revision'],source=source,sha=sha,now=now,captured=captured_at,
                expires=min(a['expires_at'],now+timedelta(seconds=30)))
            row=one(s,'select * from sp_v3_ext.anpr_recognitions where recognition_id=:id',id=rid)
        # Disk and network I/O are outside the leased transaction/lock.
        self.image_path(rid).write_bytes(image)
        return dict(row),True

    def image_path(self,rid):
        return self.images/(str(UUID(str(rid)))+'.image')

    def prior_request(self,actor,rid,digest):
        with self.db.transaction() as s:
            Repository(self.db)._actor(s,actor)
            row=one(s,'select * from sp_v3_ext.anpr_recognitions where actor_id=:actor and request_id=:rid',actor=actor,rid=rid)
            if row and row['request_hash']!=digest:raise ExtensionError('IDEMPOTENCY_CONFLICT')
            return self._view(s,row) if row else None

    def capture_context(self,actor,aid):
        with self.db.transaction() as s:
            r=self.extension.control(s);Repository(self.db)._actor(s,actor)
            a=one(s,'select * from sp_v3_ext.arrivals where arrival_id=:id',id=aid)
            d=s.get(Device,'esp32-01');now=s.scalar(text('select clock_timestamp()'))
            if not a or not a['present'] or a['state'] not in ('WAITING_CREDENTIAL','READY_FOR_REVIEW') or a['expires_at']<=now or a['context']!=context(r,d) or d.state!='ONLINE':
                raise ExtensionError('ARRIVAL_NOT_CURRENT')
            gate=s.get(GateDevice,a['gate_id']);fresh=now-timedelta(seconds=self.extension.policy.freshness)
            if not d.last_seen or d.last_seen<=fresh or a['last_seen_at']<=fresh or gate.owner_session_id or gate.state!='CLOSED' or not gate.trusted or not gate.confirmed:
                raise ExtensionError('ARRIVAL_NOT_CURRENT')
            return dict(context=a['context'],gate_id=a['gate_id'],requested_at=now)

    def finish(self,rid,result=None,error=None):
        if result is not None:
            try:
                if result.get('recognition_status') not in ('READY','REJECTED'):raise ValueError()
                ms=result['processing_time_ms']
                if type(ms) not in (int,float) or not math.isfinite(ms) or ms<0:raise ValueError()
                if result['recognition_status']=='READY':
                    canonical_plate(result['plate_normalized'])
                    confidence=result['ocr_confidence']
                    if type(confidence) not in (int,float) or not .80<=confidence<=1:raise ValueError()
                if len(json.dumps(result,allow_nan=False))>100000:raise ValueError()
            except (ValueError,TypeError,KeyError,AttributeError):
                result,error=None,'INVALID_OCR_RESULT'
        with self.db.transaction() as s:
            self.extension.control(s)
            row=one(s,'select * from sp_v3_ext.anpr_recognitions where recognition_id=:id for update',id=rid)
            if not row:raise ExtensionError('RECOGNITION_NOT_FOUND')
            if row['state']!='PROCESSING':return self._view(s,row)
            state,reason='FAILED',error or 'WORKER_UNAVAILABLE'
            if not self._current(s,row):state,reason,result='STALE','ARRIVAL_NOT_CURRENT',None
            elif result:
                if result.get('image_sha256')!=row['image_sha256']:
                    result=None;state,reason='FAILED','IMAGE_RESULT_MISMATCH'
                else:
                    state=result['recognition_status'];reason=result.get('failure_reason')
            now=s.scalar(text('select clock_timestamp()'))
            execute(s,"""update sp_v3_ext.anpr_recognitions set state=:state,completed_at=:now,
                failure_reason=:reason,plate_raw=:raw,plate_normalized=:plate,confidence=:confidence,
                processing_time_ms=:ms,result_json=cast(:result as jsonb) where recognition_id=:id""",
                id=rid,state=state,now=now,reason=reason,raw=result.get('plate_raw') if result else None,
                plate=result.get('plate_normalized') if result else None,confidence=result.get('ocr_confidence') if result else None,
                ms=result.get('processing_time_ms') if result else None,result=encoded(result) if result else None)
            s.add(AuditLog(actor_id=row['actor_id'],action='anpr.recognize',resource=str(rid),outcome=state,
                correlation_id=row['request_id'],received_at=now,details={'arrival_id':str(row['arrival_id']),'image_source':row['image_source'],'failure_reason':reason}))
            return self._view(s,one(s,'select * from sp_v3_ext.anpr_recognitions where recognition_id=:id',id=rid))

    def _view(self,s,row):
        value=dict(row)
        value.pop('request_hash',None)
        value['source_reference']='sha256:'+row['image_sha256']
        value['usable']=row['state']=='READY' and self._current(s,row)
        if row['state'] in ('READY','PROCESSING') and not self._current(s,row):
            value['recognition_status']='STALE'
        else:value['recognition_status']=row['state']
        return value

    def view(self,rid):
        with self.db.transaction() as s:
            row=one(s,'select * from sp_v3_ext.anpr_recognitions where recognition_id=:id',id=rid)
            if not row:raise ExtensionError('RECOGNITION_NOT_FOUND')
            return self._view(s,row)

    def authorize(self,actor,request_id,aid,revision,event,rid,plate,reason=''):
        normalized=canonical_plate(plate)
        h=fingerprint(dict(arrival=str(aid),revision=revision,event=str(event),recognition=str(rid),plate=normalized,reason=reason))
        with self.db.transaction() as s:
            self.extension.control(s);repo=Repository(self.db);repo._actor(s,actor)
            cached=repo._cached(s,actor,'anpr.authorize',request_id,h)
            if cached:return cached
            row=one(s,'select * from sp_v3_ext.anpr_recognitions where recognition_id=:id for update',id=rid)
            if not row or str(row['arrival_id'])!=str(aid) or row['state']!='READY' or not self._current(s,row):
                raise ExtensionError('RECOGNITION_NOT_CURRENT')
            corrected=normalized!=row['plate_normalized']
            if corrected and len(reason.strip())<3:raise ExtensionError('MANUAL_CORRECTION_REASON_REQUIRED')
            class Borrowed:
                @contextmanager
                def transaction(self):yield s
            result=Extension(Borrowed(),self.extension.policy).authorize(actor,aid,request_id,revision,event,plate)
            now=s.scalar(text('select clock_timestamp()'))
            if result.status==202:
                execute(s,"""update sp_v3_ext.anpr_recognitions set state='CONSUMED',consumed_at=:now,
                    consumed_request_id=:request,confirmed_plate=:plate,correction_reason=:reason,session_id=:session
                    where recognition_id=:id""",now=now,request=request_id,plate=normalized,reason=reason.strip(),session=UUID(result.body['session_id']),id=rid)
            s.add(IdempotencyRecord(actor_id=actor,operation='anpr.authorize',request_id=request_id,request_hash=h,
                http_status=result.status,response_json=result.body,created_at=now))
            s.add(AuditLog(actor_id=actor,action='anpr.authorize',resource=str(rid),outcome=str(result.status),correlation_id=request_id,
                received_at=now,details={'recognition_id':str(rid),'image_source':row['image_source'],
                'ocr_plate':row['plate_normalized'],'confirmed_plate':normalized,'manual_correction':corrected,'reason':reason.strip()}))
            s.flush()
            return result
