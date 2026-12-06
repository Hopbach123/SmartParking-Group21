CREATE TABLE sp_v3_ext.exit_verifications (
    session_id uuid PRIMARY KEY REFERENCES sp_v3.parking_sessions,
    arrival_id uuid NOT NULL UNIQUE REFERENCES sp_v3_ext.arrivals,
    entry_open_id uuid REFERENCES sp_v3.gate_commands,
    lost_card boolean NOT NULL,
    verified_by uuid NOT NULL REFERENCES sp_v3.operator_users,
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 300),
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (entry_open_id IS NOT NULL OR lost_card)
);

CREATE TABLE sp_v3_ext.slot_moves (
    session_id uuid NOT NULL REFERENCES sp_v3.parking_sessions,
    from_slot text NOT NULL REFERENCES sp_v3.parking_slots,
    to_slot text NOT NULL REFERENCES sp_v3.parking_slots,
    prior_revision bigint NOT NULL,
    verified_by uuid NOT NULL REFERENCES sp_v3.operator_users,
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 300),
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (session_id,prior_revision),
    CHECK (from_slot<>to_slot)
);

CREATE TABLE sp_v3_ext.recovery_reviews (
    review_id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES sp_v3.parking_sessions,
    prior_revision bigint NOT NULL,
    verified_by uuid NOT NULL REFERENCES sp_v3.operator_users,
    previous_reason text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('PRESERVE_HOLD','RESUME_ACTIVE')),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 300),
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

DO $$ DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['exit_verifications','slot_moves','recovery_reviews'] LOOP
        EXECUTE format('CREATE TRIGGER writer_boundary BEFORE INSERT ON sp_v3_ext.%I
            FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.writer_guard()', name);
        EXECUTE format('CREATE TRIGGER immutable_verification BEFORE UPDATE OR DELETE ON sp_v3_ext.%I
            FOR EACH ROW EXECUTE FUNCTION sp_v3.append_only()', name);
        EXECUTE format('GRANT SELECT, INSERT ON sp_v3_ext.%I TO sp_v3_app', name);
    END LOOP;
END $$;

-- The recorded CLOSE must belong to the current OPEN and current device context.
CREATE FUNCTION sp_v3_ext.current_crossing(sid uuid,gid text)
RETURNS TABLE (open_id uuid,closed_at timestamptz) LANGUAGE sql VOLATILE AS $$
    SELECT o.command_id,closed.received_at
    FROM sp_v3.gate_commands o
    JOIN sp_v3.gate_commands c ON c.parent_open_command_id=o.command_id
      AND (c.session_id,c.gate_id,c.run_id,c.mode_epoch,c.boot_id,c.connection_id)=
          (o.session_id,o.gate_id,o.run_id,o.mode_epoch,o.boot_id,o.connection_id)
    JOIN sp_v3.session_evidence closed ON closed.command_id=c.command_id AND closed.kind='CLOSE_ACK'
      AND (closed.session_id,closed.gate_id,closed.run_id,closed.mode_epoch)=
          (c.session_id,c.gate_id,c.run_id,c.mode_epoch)
    JOIN sp_v3.device_events close_event ON close_event.event_id=closed.event_id
      AND close_event.boot_id=c.boot_id AND close_event.connection_id=c.connection_id
      AND close_event.outcome='ACCEPTED' AND close_event.received_at=closed.received_at
    JOIN sp_v3.devices d ON d.device_id=close_event.device_id
    JOIN sp_v3.runtime_state r ON r.singleton=1
    WHERE o.session_id=sid AND o.gate_id=gid AND o.action='OPEN' AND o.state='CONFIRMED'
      AND c.action='CLOSE' AND c.state='CONFIRMED' AND closed.received_at<c.deadline_at
      AND (o.run_id,o.mode_epoch,o.boot_id,o.connection_id)=(r.run_id,d.mode_epoch,d.boot_id,d.connection_id)
      AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
      AND NOT EXISTS (SELECT 1 FROM sp_v3.gate_devices
                      WHERE gate_id=gid AND owner_session_id=sid)
      AND NOT EXISTS (SELECT 1 FROM sp_v3.gate_commands newer
                      WHERE newer.session_id=sid AND newer.gate_id=gid AND newer.action='OPEN'
                        AND newer.created_at>o.created_at)
      AND NOT EXISTS (
          SELECT 1 FROM (VALUES ('OPEN_ACK'),('ENTERED'),('CLEARED')) needed(kind)
          WHERE NOT EXISTS (
              SELECT 1 FROM sp_v3.session_evidence e JOIN sp_v3.device_events v ON v.event_id=e.event_id
              WHERE e.command_id=o.command_id AND e.kind=needed.kind
                AND (e.session_id,e.gate_id,e.run_id,e.mode_epoch)=
                    (o.session_id,o.gate_id,o.run_id,o.mode_epoch)
                AND v.device_id=d.device_id AND v.boot_id=o.boot_id AND v.connection_id=o.connection_id
                AND v.outcome='ACCEPTED' AND v.received_at=e.received_at
                AND (needed.kind<>'CLEARED' OR e.event_id=c.clear_event_id)
          )
      );
$$;

CREATE FUNCTION sp_v3_ext.fresh_slots(empty_slot text,occupied_slot text)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT EXISTS (
        SELECT 1 FROM sp_v3.parking_slots p JOIN sp_v3.devices d USING(device_id)
        WHERE p.slot_id=empty_slot AND p.trusted AND p.occupancy='EMPTY'
          AND p.received_at>clock_timestamp()-interval '30 seconds'
          AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
    ) AND (occupied_slot IS NULL OR EXISTS (
        SELECT 1 FROM sp_v3.parking_slots p JOIN sp_v3.devices d USING(device_id)
        WHERE p.slot_id=occupied_slot AND p.trusted AND p.occupancy='OCCUPIED'
          AND p.received_at>clock_timestamp()-interval '30 seconds'
          AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
    ));
$$;

CREATE FUNCTION sp_v3_ext.no_park_entry(sid uuid) RETURNS uuid LANGUAGE sql VOLATILE AS $$
    SELECT p.open_id FROM sp_v3_ext.current_crossing(sid,'ENTRY') p
    JOIN sp_v3.parking_sessions s ON s.session_id=sid
    JOIN sp_v3.parking_slots slot ON slot.slot_id=s.slot_id
    WHERE s.state='ENTRY_PENDING' AND slot.trusted AND slot.occupancy='EMPTY'
      AND slot.received_at>=p.closed_at AND slot.received_at>clock_timestamp()-interval '30 seconds'
      AND NOT EXISTS (SELECT 1 FROM sp_v3.session_evidence
                      WHERE session_id=sid AND kind='SLOT_OCCUPIED');
$$;

CREATE FUNCTION sp_v3_ext.check_exit_verification() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM sp_v3_ext.arrivals a JOIN sp_v3.parking_sessions s ON s.session_id=NEW.session_id
        JOIN sp_v3.operator_users u ON u.user_id=NEW.verified_by AND u.active
        JOIN sp_v3.devices d ON d.device_id='esp32-01'
        JOIN sp_v3.runtime_state r ON r.singleton=1
        WHERE a.arrival_id=NEW.arrival_id AND a.gate_id='EXIT' AND a.present
          AND a.expires_at>clock_timestamp() AND a.last_seen_at>clock_timestamp()-interval '30 seconds'
          AND a.context=jsonb_build_object('boot_id',d.boot_id::text,'connection_id',d.connection_id::text,
                                          'run_id',r.run_id::text,'mode_epoch',d.mode_epoch)
          AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
          AND (NEW.lost_card AND u.role='ADMIN' AND a.state IN ('WAITING_CREDENTIAL','READY_FOR_REVIEW')
               OR NOT NEW.lost_card AND u.role IN ('ADMIN','OPERATOR') AND a.state='READY_FOR_REVIEW')
          AND (NEW.entry_open_id IS NOT NULL AND NEW.entry_open_id=sp_v3_ext.no_park_entry(s.session_id)
               OR NEW.entry_open_id IS NULL AND s.state='ACTIVE')
    ) THEN
        RAISE EXCEPTION 'current vehicle arrival and parking evidence required'
            USING ERRCODE='23514', CONSTRAINT='exit_verification_evidence';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER validate_exit_verification BEFORE INSERT ON sp_v3_ext.exit_verifications
    FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.check_exit_verification();

ALTER FUNCTION sp_v3.has_complete_evidence(uuid,text,text) RENAME TO qr_rfid_complete_evidence;
CREATE FUNCTION sp_v3.has_complete_evidence(sid uuid,gid text,sensor_kind text)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT sp_v3.qr_rfid_complete_evidence(sid,gid,sensor_kind)
    OR (gid='EXIT' AND sensor_kind='SLOT_EMPTY' AND EXISTS (
        SELECT 1 FROM sp_v3_ext.exit_verifications x
        JOIN sp_v3.parking_sessions s ON s.session_id=x.session_id
        JOIN sp_v3_ext.current_crossing(sid,'EXIT') passage ON true
        JOIN sp_v3.gate_commands o ON o.command_id=passage.open_id AND o.created_at>=x.verified_at
        WHERE x.session_id=sid AND x.entry_open_id IS NOT NULL AND sp_v3_ext.fresh_slots(s.slot_id,NULL)
    ));
$$;

DROP TRIGGER validate_session ON sp_v3.parking_sessions;
ALTER FUNCTION sp_v3.session_guard() RENAME TO rc2_session_guard;
CREATE FUNCTION sp_v3.session_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE valid_move boolean := false; valid_resume boolean := false; valid_direct_exit boolean := false;
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.state<>'CREATED' THEN
            RAISE EXCEPTION 'sessions must begin CREATED' USING ERRCODE='23514';
        END IF;
        IF NOT EXISTS(SELECT 1 FROM sp_v3.cards WHERE card_id=NEW.card_id AND status='ACTIVE') OR
           NOT EXISTS(SELECT 1 FROM sp_v3.parking_slots WHERE slot_id=NEW.slot_id AND trusted AND occupancy='EMPTY') THEN
            RAISE EXCEPTION 'reservation requires active card and trusted EMPTY' USING ERRCODE='23514';
        END IF;
    ELSE
        IF (NEW.card_id,NEW.plate_raw,NEW.plate_normalized) IS DISTINCT FROM
           (OLD.card_id,OLD.plate_raw,OLD.plate_normalized) THEN
            RAISE EXCEPTION 'session identity immutable' USING ERRCODE='23514';
        END IF;
        IF NEW.slot_id<>OLD.slot_id THEN
            valid_move := NEW.state='ACTIVE' AND OLD.state IN ('ENTRY_PENDING','ACTIVE')
              AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_devices WHERE owner_session_id=OLD.session_id)
              AND sp_v3_ext.fresh_slots(OLD.slot_id,NEW.slot_id)
              AND (OLD.state='ACTIVE' OR EXISTS(SELECT 1 FROM sp_v3_ext.current_crossing(OLD.session_id,'ENTRY')))
              AND EXISTS (
                SELECT 1 FROM sp_v3_ext.slot_moves m
                JOIN sp_v3.operator_users u ON u.user_id=m.verified_by AND u.active AND u.role IN ('ADMIN','OPERATOR')
                WHERE m.session_id=OLD.session_id AND m.prior_revision=OLD.revision
                  AND NEW.revision=OLD.revision+1 AND m.from_slot=OLD.slot_id AND m.to_slot=NEW.slot_id
                  AND m.verified_at BETWEEN OLD.updated_at AND clock_timestamp()
                  AND m.verified_at>clock_timestamp()-interval '10 seconds');
            IF NOT valid_move THEN
                RAISE EXCEPTION 'slot move requires current verified observations'
                    USING ERRCODE='23514', CONSTRAINT='session_verified_slot_move';
            END IF;
        END IF;
        IF NEW.state<>OLD.state THEN
            IF OLD.state='RECOVERY' AND NEW.state='ACTIVE' THEN
                valid_resume := OLD.recovery_from_state='ACTIVE'
                  AND NOT EXISTS (SELECT 1 FROM sp_v3.gate_devices WHERE owner_session_id=OLD.session_id)
                  AND NOT EXISTS (SELECT 1 FROM sp_v3.gate_commands WHERE session_id=OLD.session_id AND state='PENDING')
                  AND EXISTS (
                    SELECT 1 FROM sp_v3_ext.recovery_reviews m
                    JOIN sp_v3.operator_users u ON u.user_id=m.verified_by AND u.active AND u.role='ADMIN'
                    JOIN sp_v3.parking_slots p ON p.slot_id=OLD.slot_id AND p.trusted AND p.occupancy='OCCUPIED'
                    JOIN sp_v3.devices d ON d.device_id=p.device_id AND d.state='ONLINE'
                    WHERE m.session_id=OLD.session_id AND m.prior_revision=OLD.revision
                      AND NEW.revision=OLD.revision+1 AND m.outcome='RESUME_ACTIVE'
                      AND m.previous_reason=OLD.recovery_reason
                      AND m.verified_at BETWEEN OLD.updated_at AND clock_timestamp()
                      AND m.verified_at>clock_timestamp()-interval '10 seconds'
                      AND p.received_at>clock_timestamp()-interval '30 seconds'
                      AND d.last_seen>clock_timestamp()-interval '30 seconds');
            END IF;
            IF NEW.state='EXIT_PENDING' THEN
                valid_direct_exit := OLD.state='ENTRY_PENDING' AND EXISTS (
                    SELECT 1 FROM sp_v3_ext.exit_verifications x
                    JOIN sp_v3_ext.current_crossing(OLD.session_id,'ENTRY') entry ON entry.open_id=x.entry_open_id
                    WHERE x.session_id=OLD.session_id AND x.entry_open_id=sp_v3_ext.no_park_entry(OLD.session_id)
                      AND NEW.entry_at=entry.closed_at AND x.verified_at>clock_timestamp()-interval '10 seconds');
                IF NOT EXISTS (SELECT 1 FROM sp_v3.cards WHERE card_id=NEW.card_id AND status='ACTIVE')
                   AND NOT EXISTS (SELECT 1 FROM sp_v3_ext.exit_verifications WHERE session_id=NEW.session_id AND lost_card
                                   AND verified_at>clock_timestamp()-interval '10 seconds') THEN
                    RAISE EXCEPTION 'blocked card requires an approved lost-card exit'
                        USING ERRCODE='23514', CONSTRAINT='session_verified_lost_exit';
                END IF;
            END IF;
            IF NOT (valid_resume OR valid_direct_exit OR
              (NEW.state='RECOVERY' AND OLD.state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING')) OR
              (OLD.state='CREATED' AND NEW.state IN ('RESERVED','CANCELLED')) OR
              (OLD.state='RESERVED' AND NEW.state IN ('ENTRY_PENDING','CANCELLED')) OR
              (OLD.state='ENTRY_PENDING' AND NEW.state='ACTIVE') OR
              (OLD.state='ACTIVE' AND NEW.state='EXIT_PENDING') OR
              (OLD.state='EXIT_PENDING' AND NEW.state='COMPLETED')) THEN
                RAISE EXCEPTION 'illegal session transition' USING ERRCODE='23514';
            END IF;
            IF NEW.state='CANCELLED' AND EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE session_id=NEW.session_id) THEN
                RAISE EXCEPTION 'cannot cancel a session with a durable command' USING ERRCODE='23514';
            END IF;
            IF NEW.state='ACTIVE' AND NOT valid_move AND NOT valid_resume
               AND NOT sp_v3.has_complete_evidence(NEW.session_id,'ENTRY','SLOT_OCCUPIED') THEN
                RAISE EXCEPTION 'entry evidence incomplete' USING ERRCODE='23514';
            END IF;
            IF NEW.state='COMPLETED' AND NOT sp_v3.has_complete_evidence(NEW.session_id,'EXIT','SLOT_EMPTY') THEN
                RAISE EXCEPTION 'exit evidence incomplete' USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    IF NEW.plate_raw !~ '^[A-Za-z0-9 .-]{5,20}$' OR
       NEW.plate_normalized<>upper(regexp_replace(NEW.plate_raw,'[ .-]','','g')) THEN
        RAISE EXCEPTION 'plate canonicalization mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER validate_session BEFORE INSERT OR UPDATE ON sp_v3.parking_sessions
    FOR EACH ROW EXECUTE FUNCTION sp_v3.session_guard();

REVOKE EXECUTE ON FUNCTION sp_v3.session_guard(),sp_v3.has_complete_evidence(uuid,text,text),
    sp_v3_ext.current_crossing(uuid,text),sp_v3_ext.no_park_entry(uuid),sp_v3_ext.fresh_slots(text,text),
    sp_v3_ext.check_exit_verification() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3.has_complete_evidence(uuid,text,text),
    sp_v3_ext.current_crossing(uuid,text),sp_v3_ext.no_park_entry(uuid),sp_v3_ext.fresh_slots(text,text) TO sp_v3_app;
