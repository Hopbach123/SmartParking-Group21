"""Operator-reviewed exceptions backed by existing arrival and sensor evidence."""

from contextlib import contextmanager
from datetime import timedelta

from .extension import ExtensionError, context, execute, one
from .models import Device, ParkingSession, ParkingSlot
from .parking import ParkingRepository, session_view
from .repository import Repository, Result, canonical_plate, fingerprint


class ParkingExceptions:
    def __init__(self, extension):
        self.extension = extension
        self.db = extension.db

    def lost_exit(self, actor, request_id, arrival_id, revision, session_id, plate, reason):
        plate = canonical_plate(plate)
        repo = Repository(self.db)
        op = 'ext.lost_card_exit'
        fp = fingerprint({'arrival_id': str(arrival_id), 'revision': revision,
                          'session_id': str(session_id), 'plate': plate, 'reason': reason})
        with self.db.transaction() as s:
            r = self.extension.control(s)
            repo._actor(s, actor, admin=True)
            cached = repo._cached(s, actor, op, request_id, fp)
            if cached:
                return cached
            if not reason:
                raise ExtensionError('REASON_REQUIRED')
            a = one(s, 'select * from sp_v3_ext.arrivals where arrival_id=:id for update', id=arrival_id)
            d = s.get(Device, 'esp32-01')
            now = execute(s, 'select clock_timestamp()').scalar_one()
            fresh_after = now - timedelta(seconds=self.extension.policy.freshness)
            if not a or a['gate_id']!='EXIT' or not a['present'] or a['revision']!=revision or (
                a['state'] not in ('WAITING_CREDENTIAL','READY_FOR_REVIEW') or a['expires_at']<=now
                or a['last_seen_at']<=fresh_after or d.state!='ONLINE' or not d.last_seen
                or d.last_seen<=fresh_after or a['context']!=context(r, d)
            ):
                raise ExtensionError('ARRIVAL_NOT_CURRENT')
            session = s.get(ParkingSession, session_id, with_for_update=True)
            if not session or session.plate_normalized!=plate or session.state not in ('ACTIVE','ENTRY_PENDING'):
                raise ExtensionError('SESSION_OR_PLATE_MISMATCH')

            class Borrowed:
                @contextmanager
                def transaction(self):
                    yield s

            result = ParkingRepository(Borrowed()).reserve_exit(
                actor, request_id, plate, None, _verified_card_id=session.card_id,
                _verified_arrival_id=arrival_id, _lost_reason=reason
            )
            if result.status==202:
                execute(s, """
                    update sp_v3_ext.arrivals set state='BOUND_TO_SESSION',session_id=:sid,revision=revision+1
                    where arrival_id=:id
                """, sid=session_id, id=arrival_id)
            return repo._finish(s, r, actor, op, request_id, fp, result, str(session.session_id),
                                audit_details={'reason': reason, 'session_id': str(session_id)})

    def update_session(self, actor, request_id, session_id, revision, action, plate, reason, target_slot=None):
        plate = canonical_plate(plate)
        repo = Repository(self.db)
        op = 'ext.session.'+action.lower()
        fp = fingerprint({'session_id': str(session_id), 'revision': revision, 'plate': plate,
                          'reason': reason, 'target_slot': target_slot})
        with self.db.transaction() as s:
            r = self.extension.control(s)
            repo._actor(s, actor, admin=action!='MOVE_SLOT')
            cached = repo._cached(s, actor, op, request_id, fp)
            if cached:
                return cached
            session = s.get(ParkingSession, session_id, with_for_update=True)
            if not session or session.revision!=revision:
                raise ExtensionError('REVISION_CONFLICT')
            if session.plate_normalized!=plate:
                raise ExtensionError('SESSION_OR_PLATE_MISMATCH')
            if not reason:
                raise ExtensionError('REASON_REQUIRED')
            now = execute(s, 'select clock_timestamp()').scalar_one()
            previous = {'state': session.state, 'slot_id': session.slot_id,
                        'recovery_reason': session.recovery_reason}
            if action=='MOVE_SLOT':
                self._move(s, session, actor, target_slot, reason, now)
            elif action in ('PRESERVE_HOLD','RESUME_ACTIVE'):
                self._review(s, session, actor, request_id, action, reason, now)
            else:
                raise ExtensionError('INVALID_EXTENSION_REQUEST')
            session.revision += 1
            session.updated_at = now
            s.flush()
            result = Result(200, session_view(session))
            return repo._finish(s, r, actor, op, request_id, fp, result, str(session_id),
                                audit_details={'reason': reason, 'previous': previous,
                                               'state': session.state, 'slot_id': session.slot_id})

    @staticmethod
    def _move(s, session, actor, target, reason, now):
        if not target or target==session.slot_id or session.state not in ('ENTRY_PENDING','ACTIVE'):
            raise ExtensionError('SLOT_MOVE_NOT_ALLOWED')
        sid = session.session_id
        if one(s, 'select 1 from sp_v3.gate_devices where owner_session_id=:sid', sid=sid):
            raise ExtensionError('GATE_BUSY')
        if not execute(s, 'select sp_v3_ext.fresh_slots(:old,:new)', old=session.slot_id, new=target).scalar_one():
            raise ExtensionError('SLOT_MOVE_OBSERVATIONS_REQUIRED')
        if one(s, """
            select 1 from sp_v3.parking_sessions where slot_id=:slot
            and state not in ('COMPLETED','CANCELLED')
        """, slot=target):
            raise ExtensionError('SLOT_ALREADY_RESERVED')
        crossing = None
        if session.state=='ENTRY_PENDING':
            crossing = one(s, "select closed_at from sp_v3_ext.current_crossing(:sid,'ENTRY')", sid=sid)
            if not crossing:
                raise ExtensionError('ENTRY_EVIDENCE_REQUIRED')
        execute(s, """
            insert into sp_v3_ext.slot_moves(session_id,from_slot,to_slot,prior_revision,verified_by,reason,verified_at)
            values(:sid,:old,:new,:rev,:actor,:reason,:now)
        """, sid=sid, old=session.slot_id, new=target, rev=session.revision, actor=actor, reason=reason, now=now)
        execute(s, """
            update sp_v3_ext.slot_departures set invalidated_at=:now,reason='VERIFIED_SLOT_MOVE'
            where session_id=:sid and invalidated_at is null
        """, sid=sid, now=now)
        if crossing:
            session.state = 'ACTIVE'
            session.entry_at = crossing['closed_at']
        session.slot_id = target

    def _review(self, s, session, actor, request_id, action, reason, now):
        if session.state!='RECOVERY':
            raise ExtensionError('RECOVERY_NOT_REQUIRED')
        if action=='RESUME_ACTIVE':
            sid = session.session_id
            device = s.get(Device, 'esp32-01')
            slot = s.get(ParkingSlot, session.slot_id)
            fresh_after = now - timedelta(seconds=self.extension.policy.freshness)
            if session.recovery_from_state!='ACTIVE' or device.state!='ONLINE' or not device.last_seen or (
                device.last_seen<=fresh_after or not slot.trusted or slot.occupancy!='OCCUPIED'
                or not slot.received_at or slot.received_at<=fresh_after
                or one(s,'select 1 from sp_v3.gate_devices where owner_session_id=:id', id=sid)
                or one(s,"select 1 from sp_v3.gate_commands where session_id=:id and state='PENDING'", id=sid)
            ):
                raise ExtensionError('RECOVERY_EVIDENCE_REQUIRED')
        execute(s, """
            insert into sp_v3_ext.recovery_reviews
            (review_id,session_id,prior_revision,verified_by,previous_reason,outcome,reason,verified_at)
            values(:id,:sid,:rev,:actor,:previous,:outcome,:reason,:now)
        """, id=request_id, sid=session.session_id, rev=session.revision, actor=actor,
            previous=session.recovery_reason, outcome=action, reason=reason, now=now)
        if action=='RESUME_ACTIVE':
            session.state = 'ACTIVE'
            session.recovery_reason = None
            session.recovery_from_state = None
