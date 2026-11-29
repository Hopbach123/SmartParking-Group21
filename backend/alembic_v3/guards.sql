-- Implementation guards required by frozen RC2; no new wire/API/state contract.
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sp_v3_app') THEN CREATE ROLE sp_v3_app NOLOGIN; END IF;
END $$;
GRANT USAGE ON SCHEMA sp_v3 TO sp_v3_app;
GRANT SELECT ON ALL TABLES IN SCHEMA sp_v3 TO sp_v3_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA sp_v3 TO sp_v3_app;
GRANT INSERT, UPDATE ON sp_v3.cards,sp_v3.parking_sessions,sp_v3.gate_commands,sp_v3.auth_sessions,sp_v3.ws_tickets,sp_v3.alerts,sp_v3.rate_limit_buckets TO sp_v3_app;
GRANT UPDATE ON sp_v3.runtime_state,sp_v3.devices,sp_v3.parking_slots,sp_v3.gate_devices TO sp_v3_app;
GRANT INSERT ON sp_v3.device_boots,sp_v3.device_events,sp_v3.session_evidence,sp_v3.audit_logs,sp_v3.idempotency_records,sp_v3.legacy_events,sp_v3.outbox TO sp_v3_app;
GRANT UPDATE(state,attempted_at) ON sp_v3.outbox TO sp_v3_app;

CREATE FUNCTION sp_v3.append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'append-only evidence/idempotency/audit' USING ERRCODE='23514'; END $$;
CREATE TRIGGER immutable_audit BEFORE UPDATE OR DELETE ON sp_v3.audit_logs FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only();
CREATE TRIGGER immutable_idempotency BEFORE UPDATE OR DELETE ON sp_v3.idempotency_records FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only();
CREATE TRIGGER immutable_events BEFORE UPDATE OR DELETE ON sp_v3.device_events FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only();
CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON sp_v3.session_evidence FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only();
CREATE TRIGGER immutable_legacy BEFORE UPDATE OR DELETE ON sp_v3.legacy_events FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only();

CREATE FUNCTION sp_v3.has_complete_evidence(sid uuid,gid text,sensor_kind text) RETURNS boolean LANGUAGE sql AS $$
 SELECT EXISTS(
  SELECT 1 FROM sp_v3.gate_commands o JOIN sp_v3.gate_commands c
   ON c.parent_open_command_id=o.command_id AND c.session_id=o.session_id AND c.gate_id=o.gate_id
   AND c.run_id=o.run_id AND c.mode_epoch=o.mode_epoch AND c.boot_id=o.boot_id AND c.connection_id=o.connection_id
  WHERE o.session_id=sid AND o.gate_id=gid AND o.action='OPEN' AND c.action='CLOSE'
   AND o.state='CONFIRMED' AND c.state='CONFIRMED'
   AND NOT EXISTS (SELECT 1 FROM (VALUES ('OPEN_ACK'),('ENTERED'),('CLEARED'),(sensor_kind)) req(kind)
    WHERE NOT EXISTS(SELECT 1 FROM sp_v3.session_evidence e WHERE e.session_id=sid AND e.command_id=o.command_id
      AND e.kind=req.kind AND e.gate_id=gid AND e.run_id=o.run_id AND e.mode_epoch=o.mode_epoch))
   AND EXISTS(SELECT 1 FROM sp_v3.session_evidence e WHERE e.session_id=sid AND e.command_id=c.command_id
     AND e.kind='CLOSE_ACK' AND e.run_id=c.run_id AND e.mode_epoch=c.mode_epoch)
   AND EXISTS(SELECT 1 FROM sp_v3.session_evidence e WHERE e.event_id=c.clear_event_id AND e.kind='CLEARED' AND e.command_id=o.command_id)
 );
$$;
CREATE FUNCTION sp_v3.session_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ok boolean;
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'CREATED' THEN RAISE EXCEPTION 'sessions must begin CREATED' USING ERRCODE='23514'; END IF;
  IF NOT EXISTS(SELECT 1 FROM sp_v3.cards WHERE card_id=NEW.card_id AND status='ACTIVE') OR
     NOT EXISTS(SELECT 1 FROM sp_v3.parking_slots WHERE slot_id=NEW.slot_id AND trusted AND occupancy='EMPTY') THEN
    RAISE EXCEPTION 'reservation requires active card and trusted EMPTY' USING ERRCODE='23514';
  END IF;
 ELSE
  IF NEW.card_id<>OLD.card_id OR NEW.slot_id<>OLD.slot_id OR NEW.plate_raw<>OLD.plate_raw OR NEW.plate_normalized<>OLD.plate_normalized THEN
   RAISE EXCEPTION 'session identity immutable' USING ERRCODE='23514'; END IF;
  IF NEW.state<>OLD.state THEN
   ok=(NEW.state='RECOVERY' AND OLD.state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING')) OR
    (OLD.state='CREATED' AND NEW.state IN ('RESERVED','CANCELLED')) OR
    (OLD.state='RESERVED' AND NEW.state IN ('ENTRY_PENDING','CANCELLED')) OR
    (OLD.state='ENTRY_PENDING' AND NEW.state='ACTIVE') OR
    (OLD.state='ACTIVE' AND NEW.state='EXIT_PENDING') OR
    (OLD.state='EXIT_PENDING' AND NEW.state='COMPLETED');
   IF NOT ok THEN RAISE EXCEPTION 'illegal session transition' USING ERRCODE='23514'; END IF;
   IF NEW.state='CANCELLED' AND EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE session_id=NEW.session_id) THEN
    RAISE EXCEPTION 'cannot cancel a session with a durable command' USING ERRCODE='23514'; END IF;
   IF NEW.state='ACTIVE' AND NOT sp_v3.has_complete_evidence(NEW.session_id,'ENTRY','SLOT_OCCUPIED') THEN
    RAISE EXCEPTION 'entry evidence incomplete' USING ERRCODE='23514'; END IF;
   IF NEW.state='COMPLETED' AND NOT sp_v3.has_complete_evidence(NEW.session_id,'EXIT','SLOT_EMPTY') THEN
    RAISE EXCEPTION 'exit evidence incomplete' USING ERRCODE='23514'; END IF;
  END IF;
 END IF;
 IF NEW.plate_raw !~ '^[A-Za-z0-9 .-]{5,20}$' OR NEW.plate_normalized<>upper(regexp_replace(NEW.plate_raw,'[ .-]','','g')) THEN
  RAISE EXCEPTION 'plate canonicalization mismatch' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_session BEFORE INSERT OR UPDATE ON sp_v3.parking_sessions FOR EACH ROW EXECUTE FUNCTION sp_v3.session_guard();

CREATE FUNCTION sp_v3.command_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent sp_v3.gate_commands;clear sp_v3.session_evidence;
BEGIN
 IF TG_OP='UPDATE' THEN
  IF ROW(NEW.gate_id,NEW.session_id,NEW.action,NEW.run_id,NEW.mode_epoch,NEW.boot_id,NEW.connection_id,NEW.clear_event_id,NEW.parent_open_command_id,NEW.deadline_at)
     IS DISTINCT FROM ROW(OLD.gate_id,OLD.session_id,OLD.action,OLD.run_id,OLD.mode_epoch,OLD.boot_id,OLD.connection_id,OLD.clear_event_id,OLD.parent_open_command_id,OLD.deadline_at) THEN
   RAISE EXCEPTION 'command identity immutable' USING ERRCODE='23514'; END IF;
  IF OLD.state<>'PENDING' AND NEW IS DISTINCT FROM OLD THEN RAISE EXCEPTION 'terminal command immutable' USING ERRCODE='23514'; END IF;
  IF NEW.state='CONFIRMED' AND OLD.state='PENDING' THEN
   IF NEW.ack_at IS NULL OR NEW.ack_at>=NEW.deadline_at OR
     NOT EXISTS(SELECT 1 FROM sp_v3.devices d JOIN sp_v3.runtime_state r ON r.singleton=1 JOIN sp_v3.parking_sessions s ON s.session_id=NEW.session_id
      WHERE d.device_id='esp32-01' AND d.state='ONLINE' AND d.boot_id=NEW.boot_id AND d.connection_id=NEW.connection_id
       AND d.mode_epoch=NEW.mode_epoch AND r.run_id=NEW.run_id AND s.state<>'RECOVERY') THEN
    RAISE EXCEPTION 'late or untrusted confirmation' USING ERRCODE='23514'; END IF;
  END IF;
  RETURN NEW;
 END IF;
 IF NOT EXISTS(SELECT 1 FROM sp_v3.devices d JOIN sp_v3.runtime_state r ON r.singleton=1
   WHERE d.device_id='esp32-01' AND d.state='ONLINE' AND d.boot_id=NEW.boot_id AND d.connection_id=NEW.connection_id
   AND d.mode_epoch=NEW.mode_epoch AND r.run_id=NEW.run_id) THEN
  RAISE EXCEPTION 'command source context untrusted' USING ERRCODE='23514'; END IF;
 IF NOT EXISTS(SELECT 1 FROM sp_v3.parking_sessions WHERE session_id=NEW.session_id
    AND state=CASE WHEN NEW.gate_id='ENTRY' THEN 'ENTRY_PENDING' ELSE 'EXIT_PENDING' END) THEN
  RAISE EXCEPTION 'command session state mismatch' USING ERRCODE='23514'; END IF;
 IF NEW.action='CLOSE' THEN
  SELECT * INTO parent FROM sp_v3.gate_commands WHERE command_id=NEW.parent_open_command_id;
  SELECT * INTO clear FROM sp_v3.session_evidence WHERE event_id=NEW.clear_event_id;
  IF parent.command_id IS NULL OR parent.action<>'OPEN' OR parent.state<>'CONFIRMED' OR
    ROW(parent.gate_id,parent.session_id,parent.run_id,parent.mode_epoch,parent.boot_id,parent.connection_id)
     IS DISTINCT FROM ROW(NEW.gate_id,NEW.session_id,NEW.run_id,NEW.mode_epoch,NEW.boot_id,NEW.connection_id) OR
    clear.event_id IS NULL OR clear.kind<>'CLEARED' OR clear.command_id<>parent.command_id OR
    clear.session_id<>NEW.session_id OR clear.gate_id<>NEW.gate_id THEN
   RAISE EXCEPTION 'CLOSE missing matching clear and parent OPEN' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_command BEFORE INSERT OR UPDATE ON sp_v3.gate_commands FOR EACH ROW EXECUTE FUNCTION sp_v3.command_guard();

CREATE FUNCTION sp_v3.outbox_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.outbox_id,NEW.command_id,NEW.payload,NEW.run_id,NEW.created_at) IS DISTINCT FROM ROW(OLD.outbox_id,OLD.command_id,OLD.payload,OLD.run_id,OLD.created_at) THEN
  RAISE EXCEPTION 'outbox payload immutable' USING ERRCODE='23514'; END IF;
 IF OLD.state IN ('ACKED','SUPPRESSED','AMBIGUOUS') AND NEW IS DISTINCT FROM OLD THEN
  RAISE EXCEPTION 'outbox terminal state immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_outbox BEFORE UPDATE ON sp_v3.outbox FOR EACH ROW EXECUTE FUNCTION sp_v3.outbox_guard();

CREATE FUNCTION sp_v3.evidence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cmd sp_v3.gate_commands;prior text;
BEGIN
 SELECT * INTO cmd FROM sp_v3.gate_commands WHERE command_id=NEW.command_id;
 IF cmd.command_id IS NULL OR cmd.run_id<>NEW.run_id OR cmd.mode_epoch<>NEW.mode_epoch THEN
  RAISE EXCEPTION 'evidence context mismatch' USING ERRCODE='23514'; END IF;
 IF NEW.kind IN ('OPEN_ACK','ENTERED','CLEARED','SLOT_OCCUPIED','SLOT_EMPTY') AND cmd.action<>'OPEN' THEN
  RAISE EXCEPTION 'evidence needs OPEN command' USING ERRCODE='23514'; END IF;
 IF NEW.kind='CLOSE_ACK' AND cmd.action<>'CLOSE' THEN RAISE EXCEPTION 'wrong ACK action' USING ERRCODE='23514'; END IF;
 prior=CASE WHEN NEW.kind='ENTERED' THEN 'OPEN_ACK' WHEN NEW.kind='CLEARED' THEN 'ENTERED' END;
 IF prior IS NOT NULL AND NOT EXISTS(SELECT 1 FROM sp_v3.session_evidence e WHERE e.command_id=NEW.command_id AND e.kind=prior AND e.received_at<=NEW.received_at) THEN
  RAISE EXCEPTION 'passage evidence out of order' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_evidence BEFORE INSERT ON sp_v3.session_evidence FOR EACH ROW EXECUTE FUNCTION sp_v3.evidence_guard();

CREATE FUNCTION sp_v3.gate_owner_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.owner_session_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM sp_v3.parking_sessions WHERE session_id=NEW.owner_session_id AND state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY')) THEN
  RAISE EXCEPTION 'gate owner must hold a non-terminal session' USING ERRCODE='23514'; END IF;
 IF OLD.owner_session_id IS NOT NULL AND NEW.owner_session_id IS DISTINCT FROM OLD.owner_session_id THEN
  IF NEW.owner_session_id IS NOT NULL OR NEW.state<>'CLOSED' OR NOT NEW.confirmed OR
    NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE gate_id=NEW.gate_id AND session_id=OLD.owner_session_id AND action='CLOSE' AND state='CONFIRMED') THEN
   RAISE EXCEPTION 'gate owner release requires confirmed CLOSE' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_gate_owner BEFORE UPDATE ON sp_v3.gate_devices FOR EACH ROW EXECUTE FUNCTION sp_v3.gate_owner_guard();
