CREATE SCHEMA sp_v3_ext;
REVOKE ALL ON SCHEMA sp_v3_ext FROM PUBLIC;
GRANT USAGE ON SCHEMA sp_v3_ext TO sp_v3_app;
CREATE TABLE sp_v3_ext.policy(singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),configuration jsonb NOT NULL);
CREATE TABLE sp_v3_ext.enrollments(
 enrollment_id uuid PRIMARY KEY,actor_id uuid NOT NULL REFERENCES sp_v3.operator_users,request_id uuid NOT NULL,
 label text NOT NULL CHECK(length(label) BETWEEN 1 AND 80),normalized_plate text NOT NULL,
 claim_hash text NOT NULL UNIQUE,expires_at timestamptz NOT NULL,claimed_at timestamptz,
 bound_card_id uuid REFERENCES sp_v3.cards,state text NOT NULL CHECK(state IN('PENDING','CLAIMED','BOUND','EXPIRED')),
 revision bigint NOT NULL DEFAULT 0,reader_id text,challenge_id uuid,challenge_expires_at timestamptz,
 context jsonb,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),bind_actor uuid,bind_request_id uuid,bind_request_hash text,UNIQUE(actor_id,request_id));
CREATE TABLE sp_v3_ext.reader_bindings(reader_id text PRIMARY KEY,gate_id text NOT NULL UNIQUE REFERENCES sp_v3.gate_devices,enabled boolean NOT NULL DEFAULT true);
INSERT INTO sp_v3_ext.reader_bindings VALUES('rfid-entry','ENTRY',true),('rfid-exit','EXIT',true);
CREATE TABLE sp_v3_ext.rfid_bindings(binding_id uuid PRIMARY KEY,card_id uuid NOT NULL UNIQUE REFERENCES sp_v3.cards,
 uid_digest text NOT NULL UNIQUE,normalized_plate text NOT NULL,enrollment_id uuid NOT NULL UNIQUE REFERENCES sp_v3_ext.enrollments,created_at timestamptz NOT NULL);
CREATE TABLE sp_v3_ext.source_state(singleton integer PRIMARY KEY CHECK(singleton=1),context jsonb NOT NULL,last_seq bigint NOT NULL);
CREATE TABLE sp_v3_ext.reader_events(event_id uuid PRIMARY KEY,payload_hash text NOT NULL,reader_id text,
 arrival_id uuid,uid_digest text,challenge_id uuid,context jsonb NOT NULL,seq bigint NOT NULL,
 received_at timestamptz NOT NULL,outcome text NOT NULL,UNIQUE(context,seq));
CREATE TABLE sp_v3_ext.arrivals(arrival_id uuid PRIMARY KEY,gate_id text NOT NULL REFERENCES sp_v3.gate_devices,
 context jsonb NOT NULL,generation bigint NOT NULL,state text NOT NULL CHECK(state IN('WAITING_CREDENTIAL','READY_FOR_REVIEW','BOUND_TO_SESSION','CANCELLED','EXPIRED','REJECTED')),
 created_at timestamptz NOT NULL,last_seen_at timestamptz NOT NULL,expires_at timestamptz NOT NULL,
 selected_read_event_id uuid REFERENCES sp_v3_ext.reader_events,session_id uuid REFERENCES sp_v3.parking_sessions,revision bigint NOT NULL DEFAULT 0,present boolean NOT NULL DEFAULT true);
CREATE UNIQUE INDEX one_waiting_arrival_per_gate ON sp_v3_ext.arrivals(gate_id) WHERE state IN('WAITING_CREDENTIAL','READY_FOR_REVIEW');
CREATE TABLE sp_v3_ext.slot_departures(departure_id uuid PRIMARY KEY,session_id uuid NOT NULL REFERENCES sp_v3.parking_sessions,
 slot_id text NOT NULL REFERENCES sp_v3.parking_slots,original_event_id uuid NOT NULL UNIQUE REFERENCES sp_v3.device_events,
 context jsonb NOT NULL,received_at timestamptz NOT NULL,invalidated_at timestamptz,reason text,
 bound_exit_open_id uuid UNIQUE REFERENCES sp_v3.gate_commands);
CREATE UNIQUE INDEX one_valid_departure ON sp_v3_ext.slot_departures(session_id) WHERE invalidated_at IS NULL;
GRANT SELECT ON ALL TABLES IN SCHEMA sp_v3_ext TO sp_v3_app;
GRANT INSERT,UPDATE ON sp_v3_ext.enrollments,sp_v3_ext.rfid_bindings,sp_v3_ext.source_state,sp_v3_ext.arrivals,sp_v3_ext.slot_departures TO sp_v3_app;
GRANT INSERT ON sp_v3_ext.reader_events TO sp_v3_app;
CREATE FUNCTION sp_v3_ext.writer_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM sp_v3.require_writer(); RETURN NEW; END $$;
DO $$ DECLARE t record; BEGIN FOR t IN SELECT tablename FROM pg_tables WHERE schemaname='sp_v3_ext' LOOP
 EXECUTE format('CREATE TRIGGER writer_boundary BEFORE INSERT OR UPDATE OR DELETE ON sp_v3_ext.%I FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.writer_guard()',t.tablename); END LOOP; END $$;
CREATE TRIGGER immutable_reader_events BEFORE UPDATE OR DELETE ON sp_v3_ext.reader_events FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only();
CREATE FUNCTION sp_v3_ext.valid_departure(sid uuid,require_bound boolean DEFAULT false) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT EXISTS(SELECT 1 FROM sp_v3_ext.slot_departures p
 JOIN sp_v3.parking_sessions s ON s.session_id=p.session_id AND s.slot_id=p.slot_id
 JOIN sp_v3.parking_slots slot ON slot.slot_id=p.slot_id AND slot.trusted AND slot.occupancy='EMPTY'
 JOIN sp_v3.devices d ON d.device_id=slot.device_id AND d.state='ONLINE'
 JOIN sp_v3.runtime_state r ON r.singleton=1
 JOIN sp_v3.device_events e ON e.event_id=p.original_event_id AND e.outcome='ACCEPTED'
 WHERE p.session_id=sid AND p.invalidated_at IS NULL AND s.state IN('ACTIVE','EXIT_PENDING')
 AND (p.context->>'boot_id')::uuid=d.boot_id AND (p.context->>'connection_id')::uuid=d.connection_id
 AND (p.context->>'run_id')::uuid=r.run_id AND (p.context->>'mode_epoch')::bigint=d.mode_epoch
 AND e.boot_id=d.boot_id AND e.connection_id=d.connection_id AND e.received_at=p.received_at
 AND e.topic='smartparking/group21/v3/devices/esp32-01/slots/'||p.slot_id||'/state'
 AND slot.received_at>clock_timestamp()-interval '30 seconds' AND d.last_seen>clock_timestamp()-interval '30 seconds'
 AND (require_bound OR p.received_at>clock_timestamp()-(SELECT (configuration->>'departure_review')::int FROM sp_v3_ext.policy)*interval '1 second')
 AND (NOT require_bound OR p.bound_exit_open_id IS NOT NULL));
$$;
ALTER FUNCTION sp_v3.has_complete_evidence(uuid,text,text) RENAME TO rc2_complete_evidence;
CREATE FUNCTION sp_v3.has_complete_evidence(sid uuid,gid text,sensor_kind text) RETURNS boolean LANGUAGE sql AS $$
 SELECT (gid<>'EXIT' OR EXISTS(SELECT 1 FROM sp_v3.parking_sessions s JOIN sp_v3.parking_slots p USING(slot_id) WHERE s.session_id=sid AND p.trusted AND p.occupancy='EMPTY')) AND (sp_v3.rc2_complete_evidence(sid,gid,sensor_kind) OR
 (gid='EXIT' AND sensor_kind='SLOT_EMPTY' AND sp_v3_ext.valid_departure(sid,true) AND EXISTS(
 SELECT 1 FROM sp_v3_ext.slot_departures p JOIN sp_v3.gate_commands o ON o.command_id=p.bound_exit_open_id
 JOIN sp_v3.gate_commands c ON c.parent_open_command_id=o.command_id
 JOIN sp_v3.devices d ON d.device_id='esp32-01'
 WHERE p.session_id=sid AND p.invalidated_at IS NULL AND o.session_id=sid AND o.gate_id='EXIT' AND o.action='OPEN'
 AND o.state='CONFIRMED' AND c.action='CLOSE' AND c.state='CONFIRMED' AND c.session_id=sid AND c.gate_id='EXIT'
 AND (o.run_id,o.mode_epoch,o.boot_id,o.connection_id)=(c.run_id,c.mode_epoch,c.boot_id,c.connection_id)
 AND o.boot_id=d.boot_id AND o.connection_id=d.connection_id AND o.mode_epoch=d.mode_epoch
 AND NOT EXISTS(SELECT 1 FROM (VALUES('OPEN_ACK'),('ENTERED'),('CLEARED')) need(kind) WHERE NOT EXISTS(
 SELECT 1 FROM sp_v3.session_evidence e JOIN sp_v3.device_events v ON v.event_id=e.event_id
 WHERE e.command_id=o.command_id AND e.session_id=sid AND e.gate_id='EXIT' AND e.kind=need.kind
 AND e.run_id=o.run_id AND e.mode_epoch=o.mode_epoch AND v.boot_id=o.boot_id AND v.connection_id=o.connection_id))
 AND EXISTS(SELECT 1 FROM sp_v3.session_evidence e WHERE e.command_id=c.command_id AND e.session_id=sid AND e.kind='CLOSE_ACK'
 AND e.gate_id='EXIT' AND e.run_id=c.run_id AND e.mode_epoch=c.mode_epoch AND e.received_at<c.deadline_at)
 AND EXISTS(SELECT 1 FROM sp_v3.session_evidence e WHERE e.event_id=c.clear_event_id AND e.command_id=o.command_id AND e.kind='CLEARED')
 AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands newer WHERE newer.session_id=sid AND newer.gate_id='EXIT' AND newer.action='OPEN' AND newer.created_at>o.created_at)
 )));
$$;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA sp_v3_ext FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3_ext.valid_departure(uuid,boolean) TO sp_v3_app;
REVOKE EXECUTE ON FUNCTION sp_v3.has_complete_evidence(uuid,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3.has_complete_evidence(uuid,text,text),sp_v3.rc2_complete_evidence(uuid,text,text) TO sp_v3_app;
REVOKE UPDATE ON sp_v3_ext.rfid_bindings FROM sp_v3_app;
CREATE FUNCTION sp_v3_ext.departure_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.bound_exit_open_id IS NOT NULL OR NEW.invalidated_at IS NOT NULL OR NOT EXISTS(
   SELECT 1 FROM sp_v3.device_events e JOIN sp_v3.parking_sessions s ON s.session_id=NEW.session_id
   JOIN sp_v3.parking_slots p ON p.slot_id=s.slot_id JOIN sp_v3.devices d ON d.device_id=p.device_id
   JOIN sp_v3.runtime_state r ON r.singleton=1
   WHERE e.event_id=NEW.original_event_id AND e.outcome='ACCEPTED' AND e.received_at=NEW.received_at
   AND e.topic='smartparking/group21/v3/devices/esp32-01/slots/'||NEW.slot_id||'/state'
   AND s.state='ACTIVE' AND s.slot_id=NEW.slot_id AND p.trusted AND p.occupancy='EMPTY' AND d.state='ONLINE'
   AND NEW.context=jsonb_build_object('boot_id',d.boot_id::text,'connection_id',d.connection_id::text,'run_id',r.run_id::text,'mode_epoch',d.mode_epoch)
   AND e.boot_id=d.boot_id AND e.connection_id=d.connection_id
  ) THEN RAISE EXCEPTION 'Invalid departure evidence' USING ERRCODE='23514'; END IF;
 ELSE
  IF (NEW.departure_id,NEW.session_id,NEW.slot_id,NEW.original_event_id,NEW.context,NEW.received_at) IS DISTINCT FROM
     (OLD.departure_id,OLD.session_id,OLD.slot_id,OLD.original_event_id,OLD.context,OLD.received_at)
     OR (OLD.invalidated_at IS NOT NULL AND NEW.invalidated_at IS DISTINCT FROM OLD.invalidated_at)
     OR (OLD.bound_exit_open_id IS NOT NULL AND NEW.bound_exit_open_id IS DISTINCT FROM OLD.bound_exit_open_id) THEN
   RAISE EXCEPTION 'Departure identity/invalidation immutable' USING ERRCODE='23514'; END IF;
  IF NEW.bound_exit_open_id IS DISTINCT FROM OLD.bound_exit_open_id AND NOT EXISTS(
   SELECT 1 FROM sp_v3.gate_commands c WHERE c.command_id=NEW.bound_exit_open_id AND c.session_id=NEW.session_id
   AND c.gate_id='EXIT' AND c.action='OPEN' AND c.state='PENDING' AND c.created_at>=NEW.received_at
   AND c.run_id=(NEW.context->>'run_id')::uuid AND c.boot_id=(NEW.context->>'boot_id')::uuid
   AND c.connection_id=(NEW.context->>'connection_id')::uuid AND c.mode_epoch=(NEW.context->>'mode_epoch')::bigint
  ) THEN RAISE EXCEPTION 'Invalid departure EXIT binding' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION sp_v3_ext.departure_guard() FROM PUBLIC;
CREATE TRIGGER validate_departure BEFORE INSERT OR UPDATE ON sp_v3_ext.slot_departures FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.departure_guard();
