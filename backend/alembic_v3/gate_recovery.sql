-- Explicit, owner-approved manual verification; never fabricates RC2 passage.
CREATE TABLE sp_v3_ext.gate_recoveries (
 recovery_id uuid PRIMARY KEY, session_id uuid NOT NULL REFERENCES sp_v3.parking_sessions,
 gate_id text NOT NULL CHECK(gate_id IN ('ENTRY','EXIT')),
 original_open_id uuid NOT NULL REFERENCES sp_v3.gate_commands,
 verified_by uuid NOT NULL REFERENCES sp_v3.operator_users,
 prior_revision bigint NOT NULL, reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 1 AND 300),
 request_hash char(64) NOT NULL, context jsonb NOT NULL,
 challenge_id uuid NOT NULL UNIQUE, command_id uuid NOT NULL UNIQUE,
 state text NOT NULL CHECK(state IN ('WAITING_SENSOR','READY','ATTEMPTED','CLOSED','RESUMED','ERROR','TIMEOUT','AMBIGUOUS')),
 created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
 probe_sent_at timestamptz, sensor_event_id uuid, sensor_at timestamptz,
 command_payload jsonb, command_deadline timestamptz, attempted_at timestamptz, publish_entered_at timestamptz,
 closed_event_id uuid, closed_at timestamptz, outcome text,
 CHECK(expires_at>created_at)
);
CREATE UNIQUE INDEX one_gate_recovery_attempt ON sp_v3_ext.gate_recoveries(gate_id)
 WHERE state IN ('WAITING_SENSOR','READY','ATTEMPTED');
CREATE TABLE sp_v3_ext.gate_recovery_events (
 event_id uuid PRIMARY KEY, recovery_id uuid NOT NULL REFERENCES sp_v3_ext.gate_recoveries,
 topic text NOT NULL, payload jsonb NOT NULL, payload_hash char(64) NOT NULL,
 received_at timestamptz NOT NULL, outcome text NOT NULL
);
ALTER TABLE sp_v3_ext.gate_recoveries ADD FOREIGN KEY(sensor_event_id) REFERENCES sp_v3_ext.gate_recovery_events;
ALTER TABLE sp_v3_ext.gate_recoveries ADD FOREIGN KEY(closed_event_id) REFERENCES sp_v3_ext.gate_recovery_events;
CREATE TRIGGER writer_boundary BEFORE INSERT OR UPDATE OR DELETE ON sp_v3_ext.gate_recoveries
 FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.writer_guard();
CREATE TRIGGER writer_boundary BEFORE INSERT OR UPDATE OR DELETE ON sp_v3_ext.gate_recovery_events
 FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.writer_guard();
CREATE TRIGGER immutable_event BEFORE UPDATE OR DELETE ON sp_v3_ext.gate_recovery_events
 FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only();
GRANT SELECT,INSERT,UPDATE ON sp_v3_ext.gate_recoveries TO sp_v3_app;
GRANT SELECT,INSERT ON sp_v3_ext.gate_recovery_events TO sp_v3_app;

CREATE FUNCTION sp_v3_ext.recovery_closure_valid(sid uuid,gid text,opened uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
 SELECT EXISTS (
  SELECT 1 FROM sp_v3_ext.gate_recoveries v
  JOIN sp_v3_ext.gate_recovery_events obs ON obs.event_id=v.sensor_event_id AND obs.outcome='SENSOR_CLEAR'
  JOIN sp_v3_ext.gate_recovery_events ack ON ack.event_id=v.closed_event_id AND ack.outcome='CLOSED_ACK'
  JOIN sp_v3.operator_users u ON u.user_id=v.verified_by AND u.active AND u.role='ADMIN'
  JOIN sp_v3.parking_sessions s ON s.session_id=v.session_id
  JOIN sp_v3.devices d ON d.device_id='esp32-01'
  JOIN sp_v3.runtime_state r ON r.singleton=1
  WHERE v.session_id=sid AND v.gate_id=gid AND v.original_open_id=opened
   AND v.state IN ('CLOSED','RESUMED') AND s.state='RECOVERY' AND s.revision=v.prior_revision
   AND s.recovery_from_state='ENTRY_PENDING' AND gid='ENTRY'
   AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
   AND v.context=jsonb_build_object('boot_id',d.boot_id::text,'connection_id',d.connection_id::text,'run_id',r.run_id::text,'mode_epoch',d.mode_epoch)
   AND obs.recovery_id=v.recovery_id AND ack.recovery_id=v.recovery_id
   AND obs.received_at=v.sensor_at AND v.sensor_at>=v.created_at AND v.sensor_at<v.expires_at
   AND v.attempted_at>=v.sensor_at AND v.attempted_at<v.sensor_at+interval '5 seconds'
   AND v.publish_entered_at>=v.attempted_at AND v.publish_entered_at<v.command_deadline
   AND v.closed_at=ack.received_at AND v.closed_at>=v.publish_entered_at AND v.closed_at<v.command_deadline
   AND v.closed_at>clock_timestamp()-interval '10 seconds'
   AND obs.payload->>'presence'='CLEAR' AND obs.payload->>'safety'='CLEAR' AND obs.payload->>'status'='READY'
   AND ack.payload->>'presence'='CLEAR' AND ack.payload->>'safety'='CLEAR' AND ack.payload->>'status'='CLOSED'
   AND ack.payload->>'command_id'=v.command_id::text AND ack.payload->>'session_id'=sid::text
   AND ack.payload->>'gate_id'=gid AND ack.payload->>'challenge_id'=v.challenge_id::text
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE gate_id=gid AND state='PENDING')
 );
$$;

CREATE FUNCTION sp_v3_ext.gate_recovery_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'WAITING_SENSOR' OR NEW.sensor_event_id IS NOT NULL OR NEW.closed_event_id IS NOT NULL
   OR NOT EXISTS (
    SELECT 1 FROM sp_v3.parking_sessions s JOIN sp_v3.gate_devices g ON g.owner_session_id=s.session_id
    JOIN sp_v3.gate_commands o ON o.command_id=g.current_open_command_id
    JOIN sp_v3.operator_users u ON u.user_id=NEW.verified_by AND u.active AND u.role='ADMIN'
    WHERE s.session_id=NEW.session_id AND s.state='RECOVERY' AND s.recovery_from_state='ENTRY_PENDING'
     AND s.revision=NEW.prior_revision AND NEW.gate_id='ENTRY' AND g.gate_id=NEW.gate_id
     AND o.command_id=NEW.original_open_id AND o.state='CONFIRMED' AND o.action='OPEN'
   ) THEN RAISE EXCEPTION 'Recovery requires current verified held ENTRY' USING ERRCODE='23514'; END IF;
 ELSE
  IF (NEW.recovery_id,NEW.session_id,NEW.gate_id,NEW.original_open_id,NEW.verified_by,NEW.prior_revision,
      NEW.reason,NEW.request_hash,NEW.context,NEW.challenge_id,NEW.command_id,NEW.created_at,NEW.expires_at)
     IS DISTINCT FROM
     (OLD.recovery_id,OLD.session_id,OLD.gate_id,OLD.original_open_id,OLD.verified_by,OLD.prior_revision,
      OLD.reason,OLD.request_hash,OLD.context,OLD.challenge_id,OLD.command_id,OLD.created_at,OLD.expires_at) THEN
   RAISE EXCEPTION 'Recovery identity immutable' USING ERRCODE='23514'; END IF;
  IF OLD.state IN ('RESUMED','ERROR','TIMEOUT','AMBIGUOUS') AND NEW IS DISTINCT FROM OLD THEN
   RAISE EXCEPTION 'Recovery terminal immutable' USING ERRCODE='23514'; END IF;
  IF (OLD.sensor_event_id IS NOT NULL AND (NEW.sensor_event_id,NEW.sensor_at) IS DISTINCT FROM (OLD.sensor_event_id,OLD.sensor_at))
   OR (OLD.command_payload IS NOT NULL AND (NEW.command_payload,NEW.command_deadline) IS DISTINCT FROM (OLD.command_payload,OLD.command_deadline))
   OR (OLD.closed_event_id IS NOT NULL AND (NEW.closed_event_id,NEW.closed_at) IS DISTINCT FROM (OLD.closed_event_id,OLD.closed_at))
   OR (OLD.probe_sent_at IS NOT NULL AND NEW.probe_sent_at IS DISTINCT FROM OLD.probe_sent_at)
   OR (OLD.attempted_at IS NOT NULL AND NEW.attempted_at IS DISTINCT FROM OLD.attempted_at)
   OR (OLD.publish_entered_at IS NOT NULL AND NEW.publish_entered_at IS DISTINCT FROM OLD.publish_entered_at) THEN
   RAISE EXCEPTION 'Recovery evidence/attempt immutable' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_recovery BEFORE INSERT OR UPDATE ON sp_v3_ext.gate_recoveries
 FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.gate_recovery_guard();
REVOKE EXECUTE ON FUNCTION sp_v3_ext.gate_recovery_guard(),sp_v3_ext.recovery_closure_valid(uuid,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3_ext.recovery_closure_valid(uuid,text,uuid) TO sp_v3_app;
