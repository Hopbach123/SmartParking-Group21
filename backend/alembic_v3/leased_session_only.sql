-- Authoritative DML must run on the PostgreSQL backend holding the lease.
-- No commit-time constraint is a security boundary: session death aborts its tx.
CREATE OR REPLACE FUNCTION sp_v3.require_writer() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
 SET search_path=pg_catalog,sp_v3 AS $$
DECLARE r sp_v3.runtime_state; started timestamptz;
BEGIN
 IF session_user<>'sp_v3_app' THEN RETURN; END IF;
 SELECT * INTO r FROM sp_v3.runtime_state WHERE singleton=1 FOR UPDATE;
 SELECT backend_start INTO started FROM pg_catalog.pg_stat_activity
  WHERE pid=pg_backend_pid() AND datname=current_database() AND usename=session_user;
 IF r.writer_pid IS NULL OR pg_backend_pid() IS DISTINCT FROM r.writer_pid
  OR started IS DISTINCT FROM r.writer_started OR NOT EXISTS (
   SELECT 1 FROM pg_catalog.pg_locks l WHERE l.locktype='advisory'
    AND l.classid=21021 AND l.objid=300 AND l.objsubid=2 AND l.granted
    AND l.mode='ExclusiveLock' AND l.pid=pg_backend_pid()
  ) THEN RAISE EXCEPTION 'WRITER_FENCED' USING ERRCODE='42501'; END IF;
 -- Pin authority through this transaction's COMMIT/ROLLBACK as well. Even a
 -- runtime caller voluntarily releasing its session-level lock cannot allow
 -- takeover before the authoritative transaction finishes.
 PERFORM pg_advisory_xact_lock(21021,300);
END $$;
REVOKE EXECUTE ON FUNCTION sp_v3.authorize_delegate(integer) FROM sp_v3_app;
UPDATE sp_v3.runtime_state SET writer_delegates='{}'::jsonb;
DO $$ DECLARE t record; BEGIN
 FOR t IN SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='sp_v3' LOOP
  EXECUTE format('DROP TRIGGER zz_writer_commit ON sp_v3.%I',t.tablename);
 END LOOP;
END $$;
