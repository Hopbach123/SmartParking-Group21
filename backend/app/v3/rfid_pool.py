"""Inventory workflows for the existing RFID readers."""

from datetime import timedelta
import secrets
from uuid import uuid4

from sqlalchemy import text

from .extension import ExtensionError, context, digest, encoded, execute, one
from .models import Card
from .repository import Repository, Result, fingerprint


class RFIDPool:
    def __init__(self, extension):
        self.extension = extension
        self.db = extension.db

    def arm(self, actor, reader, label):
        label = label.strip()
        if not label or len(label) > 80 or any(ord(character) < 32 for character in label):
            raise ExtensionError('INVALID_LABEL')
        with self.db.transaction() as s:
            r = self.extension.control(s)
            Repository(self.db)._actor(s, actor, admin=True)
            d, now = self.extension.ready_reader(s, reader)
            self.extension.supersede_challenges(s, reader, now)
            challenge = uuid4()
            ttl = self.extension.policy.challenge_ttl
            ctx = context(r, d)
            execute(s, """
                insert into sp_v3_ext.pool_intakes
                (challenge_id,actor_id,reader_id,label,context,opened_at,expires_at)
                values (:id,:actor,:reader,:label,cast(:ctx as jsonb),:now,:expires)
            """, id=challenge, actor=actor, reader=reader, label=label,
                ctx=encoded(ctx), now=now, expires=now+timedelta(seconds=ttl))
            return dict(schema_version='qr-rfid-arrival/1', reader_id=reader,
                        challenge_id=str(challenge), ttl_seconds=ttl, **ctx)

    def register(self, actor, request_id, challenge, event):
        repo = Repository(self.db)
        op = 'ext.pool.register'
        fp = fingerprint({'challenge_id': str(challenge), 'event_id': str(event)})
        with self.db.transaction() as s:
            r = self.extension.control(s)
            repo._actor(s, actor, admin=True)
            cached = repo._cached(s, actor, op, request_id, fp)
            if cached:
                return cached
            intake = one(s, """
                select * from sp_v3_ext.pool_intakes
                where challenge_id=:id and actor_id=:actor and expires_at>clock_timestamp()
                  and superseded_at is null
            """, id=challenge, actor=actor)
            if not intake:
                raise ExtensionError('READER_EVIDENCE_REQUIRED')
            d, now = self.extension.ready_reader(s, intake['reader_id'])
            if intake['context'] != context(r, d):
                raise ExtensionError('READER_EVIDENCE_REQUIRED')
            reading = one(s, """
                select e.uid_digest from sp_v3_ext.reader_events e
                where e.event_id=:id and e.challenge_id=:challenge and e.reader_id=:reader
                  and e.context=cast(:ctx as jsonb) and e.outcome='ENROLLMENT_READ'
                  and exists (
                      select 1 from sp_v3_ext.reader_events ack
                      where ack.context=e.context and ack.reader_id=e.reader_id
                        and ack.challenge_id=e.challenge_id and ack.seq<e.seq
                        and ack.outcome='ENROLLMENT_ARMED'
                  ) and not exists (
                      select 1 from sp_v3_ext.reader_events later
                      where later.context=e.context and later.reader_id=e.reader_id and later.seq>e.seq
                        and (later.outcome='ARRIVAL_ACCEPTED' or
                        (later.outcome='ENROLLMENT_ARMED' and later.challenge_id<>e.challenge_id))
                  )
            """, id=event, challenge=challenge, reader=intake['reader_id'],
                ctx=encoded(intake['context']))
            if not reading:
                raise ExtensionError('READER_EVIDENCE_REQUIRED')
            if self.extension.uid_registered(s, reading['uid_digest']):
                raise ExtensionError('RFID_ALREADY_BOUND')
            cid = uuid4()
            s.add(Card(card_id=cid, token_hash=digest(secrets.token_urlsafe(32)),
                       registration_actor_id=actor, registration_request_id=request_id,
                       label=intake['label'], status='ACTIVE', created_at=now, revision=0))
            s.flush()
            execute(s, """
                insert into sp_v3_ext.pool_cards(card_id,uid_digest,challenge_id,registration_read_event_id)
                values (:card,:uid,:challenge,:event)
            """, card=cid, uid=reading['uid_digest'], challenge=challenge, event=event)
            execute(s, 'update sp_v3_ext.pool_intakes set superseded_at=:now where challenge_id=:id',
                    now=now, id=challenge)
            return repo._finish(s, r, actor, op, request_id, fp, Result(201, {
                'card_id': str(cid), 'label': intake['label'], 'state': 'AVAILABLE'
            }), str(cid))

    def inventory(self, search=''):
        with self.db.transaction() as s:
            return self.inventory_view(s, search)

    @staticmethod
    def inventory_view(s, search=''):
        return [dict(row) for row in execute(s, """
                select c.card_id,c.label,c.created_at,left(p.uid_digest,12) as fingerprint,
                    case when p.state<>'READY' then p.state
                      when c.status<>'ACTIVE' then 'BLOCKED'
                      when a.session_id is null then 'AVAILABLE'
                      when ps.state='COMPLETED' then 'RETURN_PENDING'
                      else 'IN_USE' end as state,
                    ps.session_id,ps.plate_normalized as plate,ps.state as session_state,ps.slot_id
                from sp_v3_ext.pool_cards p join sp_v3.cards c using(card_id)
                left join sp_v3_ext.pool_assignments a on a.card_id=p.card_id and a.returned_at is null
                left join sp_v3.parking_sessions ps on ps.session_id=a.session_id
                where :q='' or strpos(lower(c.label),lower(:q))>0
                    or strpos(lower(coalesce(ps.plate_normalized,'')),lower(:q))>0
                order by c.created_at desc,c.card_id
        """, q=search.strip()).mappings()]

    def history(self, card):
        with self.db.transaction() as s:
            if not one(s, 'select 1 from sp_v3_ext.pool_cards where card_id=:card', card=card):
                raise ExtensionError('CARD_NOT_FOUND')
            sessions = execute(s, """
                select s.session_id,s.plate_normalized as plate,s.slot_id,s.created_at,s.exit_at,s.state,
                       a.returned_at,a.returned_by
                from sp_v3_ext.pool_assignments a join sp_v3.parking_sessions s using(session_id)
                where a.card_id=:card order by s.created_at desc limit 100
            """, card=card).mappings()
            actions = execute(s, """
                select actor_id,action,received_at,details
                from sp_v3.audit_logs where resource=:card and action like 'ext.pool.%'
                order by received_at desc limit 100
            """, card=str(card)).mappings()
            return {'sessions': [dict(row) for row in sessions], 'actions': [dict(row) for row in actions]}

    def update(self, actor, request_id, card, action, session, reason):
        repo = Repository(self.db)
        op = 'ext.pool.'+action.lower()
        fp = fingerprint({'card_id': str(card), 'session_id': str(session) if session else None,
                          'reason': reason})
        with self.db.transaction() as s:
            r = self.extension.control(s)
            repo._actor(s, actor, admin=action!='RETURN')
            cached = repo._cached(s, actor, op, request_id, fp)
            if cached:
                return cached
            p = one(s, 'select * from sp_v3_ext.pool_cards where card_id=:id for update', id=card)
            if not p:
                raise ExtensionError('CARD_NOT_FOUND')
            assigned = one(s, """
                select a.session_id,s.state from sp_v3_ext.pool_assignments a
                join sp_v3.parking_sessions s using(session_id)
                where a.card_id=:card and a.returned_at is null
            """, card=card)
            if action=='RETURN':
                if not assigned or session!=assigned['session_id'] or assigned['state']!='COMPLETED' or p['state']!='READY':
                    raise ExtensionError('CARD_RETURN_NOT_READY')
                execute(s, """
                    update sp_v3_ext.pool_assignments set returned_at=clock_timestamp(),returned_by=:actor
                    where session_id=:id and returned_at is null
                """, id=session, actor=actor)
                next_state = 'AVAILABLE'
            else:
                if assigned:
                    raise ExtensionError('CARD_IN_USE')
                if action not in ('BLOCK','UNBLOCK','LOST') or not reason:
                    raise ExtensionError('CARD_REASON_REQUIRED')
                if p['state']=='LOST':
                    raise ExtensionError('CARD_REPORTED_LOST')
                stored = {'BLOCK':'BLOCKED', 'UNBLOCK':'READY', 'LOST':'LOST'}[action]
                execute(s, 'update sp_v3_ext.pool_cards set state=:state where card_id=:id',
                        state=stored, id=card)
                next_state = 'AVAILABLE' if stored=='READY' else stored
            return repo._finish(s, r, actor, op, request_id, fp, Result(200, {
                'card_id': str(card), 'state': next_state, 'previous_state':
                    'RETURN_PENDING' if action=='RETURN' else ('AVAILABLE' if p['state']=='READY' else p['state']),
                'session_id': str(session) if session else None,
            }), str(card), audit_details={'reason': reason} if reason else None)
