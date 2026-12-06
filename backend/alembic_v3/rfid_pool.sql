CREATE TABLE sp_v3_ext.pool_intakes (
    challenge_id uuid PRIMARY KEY,
    actor_id uuid NOT NULL REFERENCES sp_v3.operator_users,
    reader_id text NOT NULL REFERENCES sp_v3_ext.reader_bindings,
    label text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 80),
    context jsonb NOT NULL,
    opened_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > opened_at),
    superseded_at timestamptz
);

CREATE TABLE sp_v3_ext.pool_cards (
    card_id uuid PRIMARY KEY REFERENCES sp_v3.cards,
    uid_digest text NOT NULL UNIQUE CHECK (uid_digest ~ '^[a-f0-9]{64}$'),
    challenge_id uuid NOT NULL UNIQUE REFERENCES sp_v3_ext.pool_intakes,
    registration_read_event_id uuid NOT NULL UNIQUE REFERENCES sp_v3_ext.reader_events,
    state text NOT NULL DEFAULT 'READY' CHECK (state IN ('READY','LOST','BLOCKED'))
);

CREATE TABLE sp_v3_ext.pool_assignments (
    session_id uuid PRIMARY KEY REFERENCES sp_v3.parking_sessions,
    card_id uuid NOT NULL REFERENCES sp_v3_ext.pool_cards,
    arrival_id uuid NOT NULL UNIQUE REFERENCES sp_v3_ext.arrivals,
    read_event_id uuid NOT NULL UNIQUE REFERENCES sp_v3_ext.reader_events,
    returned_at timestamptz,
    returned_by uuid REFERENCES sp_v3.operator_users,
    CHECK ((returned_at IS NULL) = (returned_by IS NULL))
);
CREATE UNIQUE INDEX one_unreturned_pool_assignment
    ON sp_v3_ext.pool_assignments(card_id) WHERE returned_at IS NULL;

DO $$ DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['pool_intakes','pool_cards','pool_assignments'] LOOP
        EXECUTE format('CREATE TRIGGER writer_boundary BEFORE INSERT OR UPDATE OR DELETE ON sp_v3_ext.%I
            FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.writer_guard()', name);
    END LOOP;
END $$;

CREATE FUNCTION sp_v3_ext.share_rfid_uid_registry() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1 FROM sp_v3.runtime_state WHERE singleton=1 FOR UPDATE;
    IF (TG_TABLE_NAME='pool_cards' AND EXISTS (
        SELECT 1 FROM sp_v3_ext.rfid_bindings WHERE uid_digest=NEW.uid_digest OR card_id=NEW.card_id
    )) OR (TG_TABLE_NAME='rfid_bindings' AND EXISTS (
        SELECT 1 FROM sp_v3_ext.pool_cards WHERE uid_digest=NEW.uid_digest OR card_id=NEW.card_id
    )) THEN
        RAISE EXCEPTION 'RFID UID or card already registered'
            USING ERRCODE='23505', CONSTRAINT='rfid_uid_unique_across_inventory';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER rfid_uid_unique BEFORE INSERT ON sp_v3_ext.rfid_bindings
    FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.share_rfid_uid_registry();
CREATE TRIGGER rfid_uid_unique BEFORE INSERT ON sp_v3_ext.pool_cards
    FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.share_rfid_uid_registry();

CREATE FUNCTION sp_v3_ext.check_pool_registration() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM sp_v3_ext.pool_intakes i
        JOIN sp_v3_ext.reader_events e USING (reader_id,challenge_id,context)
        JOIN sp_v3_ext.reader_bindings b ON b.reader_id=i.reader_id AND b.enabled
        JOIN sp_v3.runtime_state r ON r.singleton=1
        JOIN sp_v3.devices d ON d.device_id='esp32-01'
        JOIN sp_v3.cards c ON c.card_id=NEW.card_id
        JOIN sp_v3.operator_users u ON u.user_id=i.actor_id AND u.active AND u.role='ADMIN'
        WHERE i.challenge_id=NEW.challenge_id AND i.superseded_at IS NULL
        AND c.label=i.label AND c.registration_actor_id=i.actor_id AND c.status='ACTIVE'
        AND i.expires_at>clock_timestamp() AND e.event_id=NEW.registration_read_event_id
        AND e.outcome='ENROLLMENT_READ' AND e.uid_digest=NEW.uid_digest
        AND e.received_at>=i.opened_at AND e.received_at<i.expires_at
        AND i.context=jsonb_build_object('boot_id',d.boot_id::text,'connection_id',d.connection_id::text,
                'run_id',r.run_id::text,'mode_epoch',d.mode_epoch)
        AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
        AND EXISTS (SELECT 1 FROM sp_v3_ext.reader_events a
            WHERE a.reader_id=i.reader_id AND a.context=i.context AND a.challenge_id=i.challenge_id
            AND a.outcome='ENROLLMENT_ARMED' AND a.seq<e.seq)
        AND NOT EXISTS (SELECT 1 FROM sp_v3_ext.reader_events a
            WHERE a.reader_id=i.reader_id AND a.context=i.context AND a.seq>e.seq
            AND (a.outcome='ARRIVAL_ACCEPTED' OR
                (a.outcome='ENROLLMENT_ARMED' AND a.challenge_id<>i.challenge_id)))
    ) THEN
        RAISE EXCEPTION 'current RFID registration evidence required'
            USING ERRCODE='23514', CONSTRAINT='pool_registration_read_required';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER validate_pool_registration BEFORE INSERT ON sp_v3_ext.pool_cards
    FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.check_pool_registration();

CREATE FUNCTION sp_v3_ext.assign_pool_card() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE inventory sp_v3_ext.pool_cards; arrival uuid; reading uuid;
BEGIN
    SELECT * INTO inventory FROM sp_v3_ext.pool_cards WHERE card_id=NEW.card_id FOR UPDATE;
    IF NOT FOUND THEN RETURN NEW; END IF;
    IF inventory.state<>'READY' OR EXISTS (
        SELECT 1 FROM sp_v3_ext.pool_assignments WHERE card_id=NEW.card_id AND returned_at IS NULL
    ) THEN
        RAISE EXCEPTION 'RFID pool card unavailable'
            USING ERRCODE='23514', CONSTRAINT='pool_card_available';
    END IF;
    SELECT a.arrival_id,e.event_id INTO arrival,reading
      FROM sp_v3_ext.arrivals a
      JOIN sp_v3_ext.reader_events e ON e.event_id=a.selected_read_event_id AND e.arrival_id=a.arrival_id
      JOIN sp_v3_ext.reader_bindings b ON b.gate_id=a.gate_id AND b.reader_id=e.reader_id AND b.enabled
      JOIN sp_v3.devices d ON d.device_id='esp32-01'
      JOIN sp_v3.runtime_state r ON r.singleton=1
     WHERE a.gate_id='ENTRY' AND a.present AND a.state='READY_FOR_REVIEW'
       AND a.expires_at>clock_timestamp() AND a.last_seen_at>clock_timestamp()-interval '30 seconds'
       AND e.received_at>clock_timestamp()-interval '30 seconds'
       AND e.uid_digest=inventory.uid_digest AND e.outcome='ARRIVAL_READ'
       AND d.state='ONLINE' AND d.last_seen>clock_timestamp()-interval '30 seconds'
       AND e.context=a.context AND a.context=jsonb_build_object(
           'boot_id',d.boot_id::text,'connection_id',d.connection_id::text,
           'run_id',r.run_id::text,'mode_epoch',d.mode_epoch);
    IF arrival IS NULL THEN
        RAISE EXCEPTION 'current ENTRY read required for RFID pool card'
            USING ERRCODE='23514', CONSTRAINT='pool_card_current_entry_read';
    END IF;
    INSERT INTO sp_v3_ext.pool_assignments(session_id,card_id,arrival_id,read_event_id)
        VALUES (NEW.session_id,NEW.card_id,arrival,reading);
    RETURN NEW;
END $$;
CREATE TRIGGER rfid_pool_assignment AFTER INSERT ON sp_v3.parking_sessions
    FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.assign_pool_card();

CREATE FUNCTION sp_v3_ext.check_pool_return() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.returned_at IS NOT NULL OR NEW.returned_at IS NULL OR NOT EXISTS (
        SELECT 1 FROM sp_v3.parking_sessions s JOIN sp_v3_ext.pool_cards p ON p.card_id=s.card_id
        JOIN sp_v3.operator_users u ON u.user_id=NEW.returned_by AND u.active
        WHERE s.session_id=NEW.session_id AND s.state='COMPLETED' AND s.exit_at<=NEW.returned_at
        AND p.state='READY' AND u.role IN ('ADMIN','OPERATOR')
    ) THEN
        RAISE EXCEPTION 'RFID return requires a completed parking session'
            USING ERRCODE='23514', CONSTRAINT='pool_return_completed_session';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER validate_pool_return BEFORE UPDATE ON sp_v3_ext.pool_assignments
    FOR EACH ROW EXECUTE FUNCTION sp_v3_ext.check_pool_return();

GRANT SELECT ON sp_v3_ext.pool_intakes,sp_v3_ext.pool_cards,sp_v3_ext.pool_assignments TO sp_v3_app;
GRANT INSERT, UPDATE (superseded_at) ON sp_v3_ext.pool_intakes TO sp_v3_app;
GRANT INSERT, UPDATE (state) ON sp_v3_ext.pool_cards TO sp_v3_app;
GRANT UPDATE (returned_at,returned_by) ON sp_v3_ext.pool_assignments TO sp_v3_app;
ALTER FUNCTION sp_v3_ext.assign_pool_card() SECURITY DEFINER;
ALTER FUNCTION sp_v3_ext.assign_pool_card() SET search_path=pg_catalog;
REVOKE EXECUTE ON FUNCTION sp_v3_ext.share_rfid_uid_registry(),sp_v3_ext.assign_pool_card(),
    sp_v3_ext.check_pool_registration(),sp_v3_ext.check_pool_return() FROM PUBLIC;
