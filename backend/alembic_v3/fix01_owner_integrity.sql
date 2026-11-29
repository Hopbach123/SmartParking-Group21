-- Additive P02-FIX01. The 0001 migration and its SQL remain unchanged.
-- Reject an upgrade over inconsistent pending commands; never rewrite ownership.
DO $$ BEGIN
 IF EXISTS (
  SELECT 1 FROM sp_v3.gate_commands c JOIN sp_v3.gate_devices g USING(gate_id)
  WHERE c.state='PENDING' AND g.owner_session_id IS DISTINCT FROM c.session_id
 ) THEN
  RAISE EXCEPTION 'FIX01 pending command owner mismatch: migration requires review'
   USING ERRCODE='23514';
 END IF;
END $$;

-- Statement-level locking is deliberate: a row BEFORE UPDATE trigger alone runs
-- after PostgreSQL has locked the row, inverting the repository lock order.
CREATE FUNCTION sp_v3.fix01_control_lock() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM singleton FROM sp_v3.runtime_state WHERE singleton=1 FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'FIX01 runtime singleton missing' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER aa_fix01_command_lock BEFORE INSERT OR UPDATE ON sp_v3.gate_commands
 FOR EACH STATEMENT EXECUTE FUNCTION sp_v3.fix01_control_lock();
CREATE TRIGGER aa_fix01_gate_lock BEFORE UPDATE ON sp_v3.gate_devices
 FOR EACH STATEMENT EXECUTE FUNCTION sp_v3.fix01_control_lock();
CREATE TRIGGER aa_fix01_evidence_lock BEFORE INSERT ON sp_v3.session_evidence
 FOR EACH STATEMENT EXECUTE FUNCTION sp_v3.fix01_control_lock();

CREATE FUNCTION sp_v3.fix01_command_owner() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE gate sp_v3.gate_devices;
BEGIN
 -- No-op writes to historical terminal commands do not reacquire ownership.
 IF TG_OP='UPDATE' AND NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
 SELECT * INTO gate FROM sp_v3.gate_devices WHERE gate_id=NEW.gate_id FOR UPDATE;
 IF NOT FOUND OR gate.owner_session_id IS DISTINCT FROM NEW.session_id THEN
  RAISE EXCEPTION 'FIX01 command gate owner mismatch' USING ERRCODE='23514';
 END IF;
 IF TG_OP='INSERT' AND NEW.state<>'PENDING' THEN
  RAISE EXCEPTION 'FIX01 new command must begin PENDING' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER aa_fix01_command_owner BEFORE INSERT OR UPDATE ON sp_v3.gate_commands
 FOR EACH ROW EXECUTE FUNCTION sp_v3.fix01_command_owner();

CREATE FUNCTION sp_v3.fix01_ack_owner() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE gate sp_v3.gate_devices; cmd sp_v3.gate_commands; event sp_v3.device_events;
BEGIN
 -- Sensor evidence may legitimately arrive after CLOSE released the gate.
 IF NEW.kind NOT IN ('OPEN_ACK','CLOSE_ACK') THEN RETURN NEW; END IF;
 SELECT * INTO gate FROM sp_v3.gate_devices WHERE gate_id=NEW.gate_id FOR UPDATE;
 IF NOT FOUND OR gate.owner_session_id IS DISTINCT FROM NEW.session_id THEN
  RAISE EXCEPTION 'FIX01 ACK gate owner mismatch' USING ERRCODE='23514';
 END IF;
 SELECT * INTO cmd FROM sp_v3.gate_commands WHERE command_id=NEW.command_id;
 SELECT * INTO event FROM sp_v3.device_events WHERE event_id=NEW.event_id;
 IF cmd.command_id IS NULL OR cmd.state<>'CONFIRMED' OR
    cmd.session_id<>NEW.session_id OR cmd.gate_id<>NEW.gate_id OR
    cmd.run_id<>NEW.run_id OR cmd.mode_epoch<>NEW.mode_epoch OR
    event.event_id IS NULL OR event.boot_id<>cmd.boot_id OR
    event.connection_id<>cmd.connection_id OR event.device_id<>gate.device_id OR
    NOT EXISTS(SELECT 1 FROM sp_v3.devices d JOIN sp_v3.runtime_state r ON r.singleton=1
     JOIN sp_v3.parking_sessions s ON s.session_id=NEW.session_id
     WHERE d.device_id=gate.device_id AND d.state='ONLINE' AND
      d.boot_id=cmd.boot_id AND d.connection_id=cmd.connection_id AND
      d.mode_epoch=cmd.mode_epoch AND r.run_id=cmd.run_id AND s.state<>'RECOVERY') THEN
  RAISE EXCEPTION 'FIX01 ACK command/context mismatch' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER aa_fix01_ack_owner BEFORE INSERT ON sp_v3.session_evidence
 FOR EACH ROW EXECUTE FUNCTION sp_v3.fix01_ack_owner();
