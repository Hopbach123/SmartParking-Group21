-- Option A: server-authenticated session identity, never caller-supplied tokens.
ALTER TABLE sp_v3.runtime_state
 ADD COLUMN writer_pid integer,
 ADD COLUMN writer_started timestamptz,
 ADD COLUMN writer_generation bigint NOT NULL DEFAULT 0,
 ADD COLUMN writer_delegates jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE sp_v3.outbox
 ADD COLUMN authorized_generation bigint,
 ADD COLUMN publish_entered_at timestamptz;

CREATE FUNCTION sp_v3.require_writer() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,sp_v3 AS $$
DECLARE r sp_v3.runtime_state; started timestamptz;
BEGIN
 IF session_user<>'sp_v3_app' THEN RETURN; END IF;
 SELECT * INTO r FROM sp_v3.runtime_state WHERE singleton=1 FOR UPDATE;
 SELECT backend_start INTO started FROM pg_catalog.pg_stat_activity
  WHERE pid=pg_backend_pid() AND datname=current_database() AND usename=session_user;
 IF r.writer_pid IS NULL OR NOT EXISTS (
  SELECT 1 FROM pg_catalog.pg_locks l JOIN pg_catalog.pg_stat_activity a ON a.pid=l.pid
  WHERE l.locktype='advisory' AND l.classid=21021 AND l.objid=300 AND l.objsubid=2
   AND l.granted AND l.mode='ExclusiveLock' AND l.pid=r.writer_pid
   AND a.backend_start=r.writer_started AND a.datname=current_database() AND a.usename=session_user
 ) OR NOT COALESCE((pg_backend_pid()=r.writer_pid AND started=r.writer_started OR
   r.writer_delegates->>pg_backend_pid()::text=started::text),false) THEN
  RAISE EXCEPTION 'WRITER_FENCED' USING ERRCODE='42501';
 END IF;
END $$;

CREATE FUNCTION sp_v3.claim_writer() RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,sp_v3 AS $$
DECLARE started timestamptz; generation bigint;
BEGIN
 IF session_user<>'sp_v3_app' THEN RAISE EXCEPTION 'Runtime login required' USING ERRCODE='42501'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_locks WHERE locktype='advisory' AND classid=21021
    AND objid=300 AND objsubid=2 AND granted AND pid=pg_backend_pid()) THEN
  IF NOT pg_try_advisory_lock(21021,300) THEN
   RAISE EXCEPTION 'V3_WRITER_ALREADY_OWNED' USING ERRCODE='55P03';
  END IF;
 END IF;
 SELECT backend_start INTO started FROM pg_catalog.pg_stat_activity WHERE pid=pg_backend_pid();
 UPDATE sp_v3.runtime_state SET writer_pid=pg_backend_pid(),writer_started=started,
  writer_generation=writer_generation+1,writer_delegates='{}'::jsonb WHERE singleton=1
  RETURNING writer_generation INTO generation;
 RETURN generation;
END $$;

CREATE FUNCTION sp_v3.authorize_delegate(target integer) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,sp_v3 AS $$
DECLARE r sp_v3.runtime_state; started timestamptz;
BEGIN
 PERFORM sp_v3.require_writer();
 SELECT * INTO r FROM sp_v3.runtime_state WHERE singleton=1 FOR UPDATE;
 IF pg_backend_pid()<>r.writer_pid THEN RAISE EXCEPTION 'Only lease session may delegate' USING ERRCODE='42501'; END IF;
 SELECT backend_start INTO started FROM pg_catalog.pg_stat_activity
  WHERE pid=target AND datname=current_database() AND usename=session_user AND backend_type='client backend';
 IF started IS NULL THEN RAISE EXCEPTION 'Invalid delegate session' USING ERRCODE='42501'; END IF;
 UPDATE sp_v3.runtime_state SET writer_delegates=writer_delegates||jsonb_build_object(target::text,started::text)
  WHERE singleton=1;
END $$;

CREATE FUNCTION sp_v3.guard_writer() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 -- Internal SECURITY DEFINER acquisition/delegation/entry is independently checked.
 IF current_user='sp_v3_app' THEN PERFORM sp_v3.require_writer(); END IF;
 RETURN NULL;
END $$;
CREATE FUNCTION sp_v3.guard_writer_commit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF current_user='sp_v3_app' THEN PERFORM sp_v3.require_writer(); END IF;
 RETURN NULL;
END $$;
CREATE FUNCTION sp_v3.protect_writer_fields() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF current_user='sp_v3_app' AND ROW(NEW.writer_pid,NEW.writer_started,NEW.writer_generation,NEW.writer_delegates)
  IS DISTINCT FROM ROW(OLD.writer_pid,OLD.writer_started,OLD.writer_generation,OLD.writer_delegates) THEN
  RAISE EXCEPTION 'Writer metadata is server-managed' USING ERRCODE='42501';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER aa_writer_fields BEFORE UPDATE ON sp_v3.runtime_state
 FOR EACH ROW EXECUTE FUNCTION sp_v3.protect_writer_fields();
DO $$ DECLARE t record; BEGIN
 FOR t IN SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='sp_v3' LOOP
  EXECUTE format('CREATE TRIGGER a0_writer_guard BEFORE INSERT OR UPDATE OR DELETE ON sp_v3.%I FOR EACH STATEMENT EXECUTE FUNCTION sp_v3.guard_writer()',t.tablename);
  EXECUTE format('CREATE CONSTRAINT TRIGGER zz_writer_commit AFTER INSERT OR UPDATE OR DELETE ON sp_v3.%I DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (session_user = ''sp_v3_app'') EXECUTE FUNCTION sp_v3.guard_writer_commit()',t.tablename);
 END LOOP;
END $$;

CREATE FUNCTION sp_v3.stamp_outbox_authority() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF current_user='sp_v3_app' AND (NEW.authorized_generation IS DISTINCT FROM OLD.authorized_generation OR
    NEW.publish_entered_at IS DISTINCT FROM OLD.publish_entered_at) THEN
  RAISE EXCEPTION 'Dispatch authorization is server-managed' USING ERRCODE='42501';
 END IF;
 IF OLD.state='READY' AND NEW.state='ATTEMPTED' THEN
  SELECT writer_generation INTO NEW.authorized_generation FROM sp_v3.runtime_state WHERE singleton=1;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER aa_dispatch_authority BEFORE UPDATE ON sp_v3.outbox
 FOR EACH ROW EXECUTE FUNCTION sp_v3.stamp_outbox_authority();

CREATE FUNCTION sp_v3.enter_publish(cid uuid) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,sp_v3 AS $$
DECLARE o sp_v3.outbox; c sp_v3.gate_commands; r sp_v3.runtime_state;
BEGIN
 PERFORM sp_v3.require_writer();
 SELECT * INTO r FROM sp_v3.runtime_state WHERE singleton=1 FOR UPDATE;
 SELECT * INTO o FROM sp_v3.outbox WHERE command_id=cid FOR UPDATE;
 SELECT * INTO c FROM sp_v3.gate_commands WHERE command_id=cid;
 IF o.command_id IS NULL OR o.state<>'ATTEMPTED' OR o.publish_entered_at IS NOT NULL OR
  o.authorized_generation IS DISTINCT FROM r.writer_generation OR o.run_id<>r.run_id OR
  c.state<>'PENDING' OR clock_timestamp()>=c.deadline_at OR NOT EXISTS (
   SELECT 1 FROM sp_v3.devices d JOIN sp_v3.gate_devices g ON g.device_id=d.device_id
    JOIN sp_v3.parking_sessions s ON s.session_id=c.session_id
   WHERE g.gate_id=c.gate_id AND g.trusted AND g.owner_session_id=c.session_id
    AND d.state='ONLINE' AND d.boot_id=c.boot_id AND d.connection_id=c.connection_id
    AND d.mode_epoch=c.mode_epoch AND c.run_id=r.run_id AND s.state<>'RECOVERY'
  ) THEN RETURN NULL; END IF;
 UPDATE sp_v3.outbox SET publish_entered_at=clock_timestamp() WHERE command_id=cid;
 RETURN o.payload;
END $$;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA sp_v3 FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3.require_writer(),sp_v3.claim_writer(),sp_v3.authorize_delegate(integer),sp_v3.enter_publish(uuid) TO sp_v3_app;
