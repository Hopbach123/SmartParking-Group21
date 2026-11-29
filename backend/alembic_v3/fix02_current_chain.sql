-- Additive storage correlation for the RC2 OPEN -> CLOSE -> CLOSE_ACK chain.
LOCK TABLE sp_v3.gate_commands, sp_v3.gate_devices IN SHARE ROW EXCLUSIVE MODE;
ALTER TABLE sp_v3.gate_devices ADD COLUMN current_open_command_id uuid
 REFERENCES sp_v3.gate_commands(command_id) ON DELETE RESTRICT;

-- Never guess an existing chain from caller-supplied timestamps.
DO $$ BEGIN
 IF EXISTS (
  SELECT 1 FROM sp_v3.gate_commands c JOIN sp_v3.gate_devices g USING(gate_id)
  WHERE c.state='PENDING' AND g.owner_session_id IS DISTINCT FROM c.session_id
 ) OR EXISTS (
  SELECT 1 FROM sp_v3.gate_devices g WHERE g.owner_session_id IS NOT NULL
  AND (SELECT count(*) FROM sp_v3.gate_commands c WHERE c.gate_id=g.gate_id
       AND c.session_id=g.owner_session_id AND c.action='OPEN') <> 1
 ) THEN
  RAISE EXCEPTION 'FIX02 ambiguous or mismatched existing owner chain: review required'
   USING ERRCODE='23514';
 END IF;
END $$;
UPDATE sp_v3.gate_devices g SET current_open_command_id=c.command_id
 FROM sp_v3.gate_commands c WHERE c.gate_id=g.gate_id
 AND c.session_id=g.owner_session_id AND c.action='OPEN';

CREATE FUNCTION sp_v3.fix02_gate_chain_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.current_open_command_id IS DISTINCT FROM OLD.current_open_command_id THEN
  IF pg_trigger_depth()<>2 OR NOT EXISTS (
   SELECT 1 FROM sp_v3.gate_commands c WHERE c.command_id=NEW.current_open_command_id
    AND c.gate_id=NEW.gate_id AND c.session_id=NEW.owner_session_id
    AND c.action='OPEN' AND c.state='PENDING'
  ) THEN
   RAISE EXCEPTION 'FIX02 chain pointer is managed by OPEN insertion' USING ERRCODE='23514';
  END IF;
 END IF;
 IF OLD.owner_session_id IS NOT NULL AND NEW.owner_session_id IS NULL THEN
  IF EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE gate_id=NEW.gate_id AND state='PENDING') THEN
   RAISE EXCEPTION 'FIX02 owner release blocked by pending command' USING ERRCODE='23514';
  END IF;
  IF NOT EXISTS (
   SELECT 1 FROM sp_v3.gate_commands o
   JOIN sp_v3.gate_commands c ON c.parent_open_command_id=o.command_id
   JOIN sp_v3.session_evidence e ON e.command_id=c.command_id AND e.kind='CLOSE_ACK'
   JOIN sp_v3.device_events v ON v.event_id=e.event_id
   JOIN sp_v3.devices d ON d.device_id=NEW.device_id
   JOIN sp_v3.runtime_state r ON r.singleton=1
   JOIN sp_v3.parking_sessions s ON s.session_id=OLD.owner_session_id
   WHERE o.command_id=OLD.current_open_command_id AND o.action='OPEN'
    AND o.gate_id=NEW.gate_id AND o.session_id=OLD.owner_session_id AND o.state='CONFIRMED'
    AND c.action='CLOSE' AND c.state='CONFIRMED' AND c.gate_id=o.gate_id
    AND c.session_id=o.session_id AND c.run_id=o.run_id AND c.mode_epoch=o.mode_epoch
    AND c.boot_id=o.boot_id AND c.connection_id=o.connection_id
    AND e.gate_id=c.gate_id AND e.session_id=c.session_id AND e.run_id=c.run_id
    AND e.mode_epoch=c.mode_epoch AND e.received_at<c.deadline_at
    AND v.device_id=NEW.device_id AND v.boot_id=c.boot_id AND v.connection_id=c.connection_id
    AND d.state='ONLINE' AND d.boot_id=c.boot_id AND d.connection_id=c.connection_id
    AND d.mode_epoch=c.mode_epoch AND r.run_id=c.run_id AND s.state<>'RECOVERY'
  ) THEN
   RAISE EXCEPTION 'FIX02 owner release requires current chain CLOSE_ACK' USING ERRCODE='23514';
  END IF;
  NEW.current_open_command_id=NULL;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER aa_fix02_gate_chain BEFORE UPDATE ON sp_v3.gate_devices
 FOR EACH ROW EXECUTE FUNCTION sp_v3.fix02_gate_chain_guard();

CREATE FUNCTION sp_v3.fix02_open_chain() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.action='OPEN' THEN
  UPDATE sp_v3.gate_devices SET current_open_command_id=NEW.command_id
   WHERE gate_id=NEW.gate_id AND owner_session_id=NEW.session_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'FIX02 OPEN owner missing' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fix02_capture_open AFTER INSERT ON sp_v3.gate_commands
 FOR EACH ROW EXECUTE FUNCTION sp_v3.fix02_open_chain();

CREATE FUNCTION sp_v3.fix02_close_chain() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.action='CLOSE' AND NOT EXISTS (
  SELECT 1 FROM sp_v3.gate_devices WHERE gate_id=NEW.gate_id
   AND current_open_command_id=NEW.parent_open_command_id
 ) THEN
  RAISE EXCEPTION 'FIX02 CLOSE must reference current OPEN chain' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER aa_fix02_close_chain BEFORE INSERT ON sp_v3.gate_commands
 FOR EACH ROW EXECUTE FUNCTION sp_v3.fix02_close_chain();

-- Runtime cannot invoke trigger/control functions as ordinary SQL functions.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA sp_v3 FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3.has_complete_evidence(uuid,text,text) TO sp_v3_app;
