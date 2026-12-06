-- ANPR observations supplement the existing arrival authorization, never actuate.
CREATE TABLE sp_v3_ext.anpr_recognitions (
 recognition_id uuid PRIMARY KEY, request_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES sp_v3.operator_users,
 request_hash char(64) NOT NULL, arrival_id uuid NOT NULL REFERENCES sp_v3_ext.arrivals,
 gate_id text NOT NULL CHECK(gate_id IN ('ENTRY','EXIT')), arrival_generation bigint NOT NULL,
 context jsonb NOT NULL, arrival_revision bigint NOT NULL,
 image_source text NOT NULL CHECK(image_source IN ('SIMULATED_IMAGE','IMAGE_UPLOAD','LIVE_CAMERA','VIRTUAL_CAMERA')),
 image_sha256 char(64) NOT NULL, received_at timestamptz NOT NULL, captured_at timestamptz,
 requested_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
 state text NOT NULL CHECK(state IN ('PROCESSING','READY','REJECTED','FAILED','STALE','CONSUMED')),
 completed_at timestamptz, plate_raw text, plate_normalized text,
 confidence double precision CHECK(confidence BETWEEN 0 AND 1), processing_time_ms double precision CHECK(processing_time_ms>=0),
 result_json jsonb, failure_reason text,
 consumed_at timestamptz, consumed_request_id uuid, confirmed_plate text, correction_reason text,
 session_id uuid REFERENCES sp_v3.parking_sessions,
 UNIQUE(actor_id,request_id), CHECK(expires_at>requested_at),
 CHECK(length(image_sha256)=64), CHECK(result_json IS NULL OR pg_column_size(result_json)<131072)
);
CREATE INDEX anpr_arrival_lookup ON sp_v3_ext.anpr_recognitions(arrival_id,requested_at DESC);
CREATE TRIGGER writer_boundary BEFORE INSERT OR UPDATE OR DELETE ON sp_v3_ext.anpr_recognitions
 FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.writer_guard();
GRANT SELECT,INSERT,UPDATE ON sp_v3_ext.anpr_recognitions TO sp_v3_app;

CREATE FUNCTION sp_v3_ext.anpr_current(j sp_v3_ext.anpr_recognitions, bound boolean DEFAULT false)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
 SELECT EXISTS (
  SELECT 1 FROM sp_v3_ext.arrivals a
  JOIN sp_v3.devices d ON d.device_id='esp32-01'
  JOIN sp_v3.runtime_state r ON r.singleton=1
  JOIN sp_v3.gate_devices g ON g.gate_id=a.gate_id
  WHERE a.arrival_id=j.arrival_id AND a.gate_id=j.gate_id AND a.generation=j.arrival_generation
   AND a.context=j.context AND a.present AND a.expires_at>clock_timestamp()
   AND a.last_seen_at>clock_timestamp()-interval '30 seconds'
   AND j.expires_at>clock_timestamp()
   AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
   AND j.context=jsonb_build_object('boot_id',d.boot_id::text,'connection_id',d.connection_id::text,'run_id',r.run_id::text,'mode_epoch',d.mode_epoch)
   AND ((NOT bound AND a.state IN ('WAITING_CREDENTIAL','READY_FOR_REVIEW') AND g.owner_session_id IS NULL
       AND g.trusted AND g.confirmed AND g.state='CLOSED')
    OR (bound AND a.state='BOUND_TO_SESSION' AND a.session_id=j.session_id
        AND g.owner_session_id=j.session_id))
 );
$$;

CREATE FUNCTION sp_v3_ext.anpr_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Preserve ANPR history' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'PROCESSING' OR NEW.result_json IS NOT NULL OR NEW.plate_normalized IS NOT NULL
   OR NEW.completed_at IS NOT NULL OR NEW.consumed_at IS NOT NULL OR NEW.session_id IS NOT NULL
   OR NEW.requested_at>clock_timestamp() OR NEW.requested_at<clock_timestamp()-interval '10 seconds'
   OR NEW.expires_at>NEW.requested_at+interval '60 seconds'
   OR NOT sp_v3_ext.anpr_current(NEW)
   OR NOT EXISTS(SELECT 1 FROM sp_v3.operator_users WHERE user_id=NEW.actor_id AND active AND role IN ('ADMIN','OPERATOR')) THEN
   RAISE EXCEPTION 'ANPR requires a current authenticated arrival' USING ERRCODE='23514';
  END IF;
 ELSE
  IF (NEW.recognition_id,NEW.request_id,NEW.actor_id,NEW.request_hash,NEW.arrival_id,NEW.gate_id,
      NEW.arrival_generation,NEW.context,NEW.arrival_revision,NEW.image_source,NEW.image_sha256,
      NEW.received_at,NEW.captured_at,NEW.requested_at,NEW.expires_at)
   IS DISTINCT FROM (OLD.recognition_id,OLD.request_id,OLD.actor_id,OLD.request_hash,OLD.arrival_id,OLD.gate_id,
      OLD.arrival_generation,OLD.context,OLD.arrival_revision,OLD.image_source,OLD.image_sha256,
      OLD.received_at,OLD.captured_at,OLD.requested_at,OLD.expires_at) THEN
   RAISE EXCEPTION 'ANPR context and source immutable' USING ERRCODE='23514';
  END IF;
  IF NOT ((OLD.state='PROCESSING' AND NEW.state IN ('READY','REJECTED','FAILED','STALE'))
    OR (OLD.state='READY' AND NEW.state IN ('CONSUMED','STALE'))) THEN
   RAISE EXCEPTION 'Invalid ANPR transition' USING ERRCODE='23514';
  END IF;
  IF OLD.state='READY' AND (NEW.plate_raw,NEW.plate_normalized,NEW.confidence,NEW.processing_time_ms,
       NEW.result_json,NEW.completed_at) IS DISTINCT FROM
       (OLD.plate_raw,OLD.plate_normalized,OLD.confidence,OLD.processing_time_ms,OLD.result_json,OLD.completed_at) THEN
   RAISE EXCEPTION 'OCR observation immutable after completion' USING ERRCODE='23514';
  END IF;
 END IF;
 IF NEW.state='READY' AND (NOT sp_v3_ext.anpr_current(NEW) OR NEW.plate_normalized IS NULL
   OR NEW.confidence IS NULL OR NEW.confidence<0.8 OR NEW.completed_at IS NULL) THEN
  RAISE EXCEPTION 'Stale or invalid ANPR result' USING ERRCODE='23514';
 END IF;
 IF NEW.state='CONSUMED' AND (NOT sp_v3_ext.anpr_current(NEW,true)
   OR NEW.consumed_at IS NULL OR NEW.consumed_request_id IS NULL OR NEW.session_id IS NULL
   OR NOT EXISTS(SELECT 1 FROM sp_v3.parking_sessions WHERE session_id=NEW.session_id AND plate_normalized=NEW.confirmed_plate)
   OR (NEW.confirmed_plate<>NEW.plate_normalized AND length(btrim(coalesce(NEW.correction_reason,'')))<3)) THEN
  RAISE EXCEPTION 'ANPR authorization requires current bound session and audit' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER anpr_state_guard BEFORE INSERT OR UPDATE OR DELETE ON sp_v3_ext.anpr_recognitions
 FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.anpr_guard();
REVOKE ALL ON FUNCTION sp_v3_ext.anpr_current(sp_v3_ext.anpr_recognitions,boolean),sp_v3_ext.anpr_guard() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3_ext.anpr_current(sp_v3_ext.anpr_recognitions,boolean),sp_v3_ext.anpr_guard() TO sp_v3_app;
