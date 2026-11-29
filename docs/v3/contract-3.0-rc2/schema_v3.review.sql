-- P01 RC2 REVIEW DRAFT. Never applied to an operational database in P01.
-- SQLAlchemy/Alembic migration and PostgreSQL execution are P02 gates.
CREATE SCHEMA sp_v3;
SET search_path TO sp_v3;
CREATE TABLE runtime_state (
 singleton smallint PRIMARY KEY CHECK(singleton=1), run_id uuid NOT NULL,
 stream_id uuid NOT NULL, revision bigint NOT NULL CHECK(revision BETWEEN 0 AND 9007199254740991),
 updated_at timestamptz NOT NULL
);
CREATE TABLE operator_users (
 user_id uuid PRIMARY KEY, username text NOT NULL UNIQUE,
 password_hash text NOT NULL, role text NOT NULL CHECK(role IN ('OPERATOR','ADMIN','SIMULATION')),
 active boolean NOT NULL DEFAULT true, created_at timestamptz NOT NULL
);
CREATE TABLE auth_sessions (
 auth_id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES operator_users(user_id) ON DELETE RESTRICT,
 token_hash char(64) NOT NULL UNIQUE, expires_at timestamptz NOT NULL, revoked_at timestamptz,
 created_at timestamptz NOT NULL, CHECK(expires_at>created_at)
);
CREATE TABLE ws_tickets (
 ticket_id uuid PRIMARY KEY, auth_id uuid NOT NULL REFERENCES auth_sessions(auth_id) ON DELETE RESTRICT,
 ticket_hash char(64) NOT NULL UNIQUE, origin text NOT NULL, expires_at timestamptz NOT NULL, used_at timestamptz
);
CREATE TABLE devices (
 device_id text PRIMARY KEY CHECK(device_id='esp32-01'), boot_id uuid, connection_id uuid,
 mode_epoch bigint NOT NULL DEFAULT 0 CHECK(mode_epoch>=0), resync_id uuid,
 state text NOT NULL CHECK(state IN ('UNKNOWN','SYNCING','ONLINE','OFFLINE','DESYNCED')),
 last_seq bigint NOT NULL DEFAULT 0 CHECK(last_seq BETWEEN 0 AND 9007199254740991),
 max_observed_seq bigint NOT NULL DEFAULT 0 CHECK(max_observed_seq BETWEEN 0 AND 9007199254740991),
 last_seen timestamptz, baseline_at timestamptz
);
CREATE TABLE device_boots (
 device_id text NOT NULL REFERENCES devices(device_id) ON DELETE RESTRICT,
 boot_id uuid NOT NULL, first_seen_at timestamptz NOT NULL, retired_at timestamptz,
 PRIMARY KEY(device_id,boot_id)
);
CREATE TABLE parking_slots (
 slot_id text PRIMARY KEY CHECK(slot_id IN ('P01','P02','P03','P04')),
 device_id text NOT NULL REFERENCES devices(device_id) ON DELETE RESTRICT,
 occupancy text NOT NULL CHECK(occupancy IN ('EMPTY','OCCUPIED','UNKNOWN')),
 trusted boolean NOT NULL DEFAULT false, received_at timestamptz,
 revision bigint NOT NULL DEFAULT 0 CHECK(revision>=0), CHECK(trusted OR occupancy='UNKNOWN')
);
CREATE TABLE cards (
 card_id uuid PRIMARY KEY, token_hash char(64) NOT NULL UNIQUE,
 registration_actor_id uuid NOT NULL REFERENCES operator_users(user_id) ON DELETE RESTRICT,
 registration_request_id uuid NOT NULL,
 label text NOT NULL CHECK(length(label) BETWEEN 1 AND 80),
 status text NOT NULL CHECK(status IN ('ACTIVE','BLOCKED')),
 created_at timestamptz NOT NULL, revision bigint NOT NULL DEFAULT 0 CHECK(revision>=0),
 UNIQUE(registration_actor_id,registration_request_id)
);
CREATE TABLE parking_sessions (
 session_id uuid PRIMARY KEY, card_id uuid NOT NULL REFERENCES cards(card_id) ON DELETE RESTRICT,
 slot_id text NOT NULL REFERENCES parking_slots(slot_id) ON DELETE RESTRICT,
 plate_raw text NOT NULL CHECK(length(plate_raw) BETWEEN 5 AND 20),
 plate_normalized text NOT NULL CHECK(plate_normalized ~ '^[A-Z0-9]{5,12}$'),
 state text NOT NULL CHECK(state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY','COMPLETED','CANCELLED')),
 recovery_from_state text, recovery_reason text,
 created_by uuid NOT NULL REFERENCES operator_users(user_id) ON DELETE RESTRICT,
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 entry_at timestamptz, exit_at timestamptz, revision bigint NOT NULL CHECK(revision>=0),
 CHECK((state='RECOVERY')=(recovery_from_state IS NOT NULL AND recovery_reason IS NOT NULL)),
 CHECK(state NOT IN ('ACTIVE','EXIT_PENDING','COMPLETED') OR entry_at IS NOT NULL),
 CHECK((state='COMPLETED')=(exit_at IS NOT NULL)),
 CHECK(exit_at IS NULL OR exit_at>=entry_at)
);
CREATE UNIQUE INDEX one_held_slot ON parking_sessions(slot_id) WHERE state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY');
CREATE UNIQUE INDEX one_active_card ON parking_sessions(card_id) WHERE state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY');
CREATE UNIQUE INDEX one_active_plate ON parking_sessions(plate_normalized) WHERE state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY');
CREATE INDEX session_history ON parking_sessions(created_at,session_id);
CREATE TABLE gate_devices (
 gate_id text PRIMARY KEY CHECK(gate_id IN ('ENTRY','EXIT')),
 device_id text NOT NULL REFERENCES devices(device_id) ON DELETE RESTRICT,
 state text NOT NULL CHECK(state IN ('CLOSED','OPENING','OPEN','CLOSING','UNKNOWN','ERROR')),
 trusted boolean NOT NULL DEFAULT false, confirmed boolean NOT NULL DEFAULT false,
 owner_session_id uuid REFERENCES parking_sessions(session_id) ON DELETE RESTRICT,
 confirmed_at timestamptz, revision bigint NOT NULL CHECK(revision>=0),
 CHECK(NOT confirmed OR (trusted AND state IN ('CLOSED','OPEN')))
);
CREATE UNIQUE INDEX one_owner_gate_per_session ON gate_devices(owner_session_id) WHERE owner_session_id IS NOT NULL;
CREATE TABLE gate_commands (
 command_id uuid PRIMARY KEY, gate_id text NOT NULL REFERENCES gate_devices(gate_id) ON DELETE RESTRICT,
 session_id uuid NOT NULL REFERENCES parking_sessions(session_id) ON DELETE RESTRICT,
 action text NOT NULL CHECK(action IN ('OPEN','CLOSE')),
 state text NOT NULL CHECK(state IN ('PENDING','CONFIRMED','ERROR','TIMEOUT')),
 dispatch_state text NOT NULL CHECK(dispatch_state IN ('READY','ATTEMPTED','ACKED','SUPPRESSED','AMBIGUOUS')),
 terminal_at timestamptz,
 CHECK((state='PENDING')=(terminal_at IS NULL)),
 run_id uuid NOT NULL, mode_epoch bigint NOT NULL CHECK(mode_epoch>=1), boot_id uuid NOT NULL, connection_id uuid NOT NULL,
 request_hash char(64) NOT NULL, clear_event_id uuid,
 parent_open_command_id uuid REFERENCES gate_commands(command_id) ON DELETE RESTRICT,
 created_at timestamptz NOT NULL, deadline_at timestamptz NOT NULL, ack_at timestamptz, error_code text,
 CHECK(deadline_at>created_at), CHECK((action='CLOSE')=(clear_event_id IS NOT NULL)),
 CHECK((action='CLOSE')=(parent_open_command_id IS NOT NULL)),
 CHECK((state='CONFIRMED')=(ack_at IS NOT NULL)), UNIQUE(command_id,gate_id,session_id)
);
CREATE UNIQUE INDEX one_pending_per_gate ON gate_commands(gate_id) WHERE state='PENDING';
CREATE INDEX command_deadlines ON gate_commands(deadline_at) WHERE state='PENDING';
CREATE TABLE device_events (
 event_id uuid PRIMARY KEY, device_id text NOT NULL REFERENCES devices(device_id) ON DELETE RESTRICT,
 boot_id uuid NOT NULL, connection_id uuid NOT NULL, seq bigint,
 topic text NOT NULL, payload_hash char(64) NOT NULL, received_at timestamptz NOT NULL,
 outcome text NOT NULL, UNIQUE(device_id,boot_id,seq),
 CHECK(seq IS NULL OR seq BETWEEN 1 AND 9007199254740991)
);
CREATE INDEX events_time ON device_events(received_at,event_id);
CREATE TABLE session_evidence (
 event_id uuid PRIMARY KEY REFERENCES device_events(event_id) ON DELETE RESTRICT,
 session_id uuid NOT NULL REFERENCES parking_sessions(session_id) ON DELETE RESTRICT,
 command_id uuid NOT NULL, gate_id text NOT NULL,
 kind text NOT NULL CHECK(kind IN ('OPEN_ACK','ENTERED','CLEARED','CLOSE_ACK','SLOT_OCCUPIED','SLOT_EMPTY')),
 run_id uuid NOT NULL, mode_epoch bigint NOT NULL CHECK(mode_epoch>=1), received_at timestamptz NOT NULL,
 FOREIGN KEY(command_id,gate_id,session_id) REFERENCES gate_commands(command_id,gate_id,session_id) ON DELETE RESTRICT,
 UNIQUE(session_id,command_id,kind)
);
ALTER TABLE gate_commands ADD CONSTRAINT clear_evidence_fk FOREIGN KEY(clear_event_id) REFERENCES session_evidence(event_id) ON DELETE RESTRICT;
CREATE TABLE alerts (
 alert_id uuid PRIMARY KEY, code text NOT NULL, entity_id text NOT NULL,
 severity text NOT NULL CHECK(severity IN ('INFO','WARNING','CRITICAL')),
 status text NOT NULL CHECK(status IN ('OPEN','ACKNOWLEDGED','RESOLVED')),
 occurrences bigint NOT NULL CHECK(occurrences>=1), created_at timestamptz NOT NULL,
 last_seen_at timestamptz NOT NULL, resolved_at timestamptz,
 revision bigint NOT NULL CHECK(revision>=0), CHECK((status='RESOLVED')=(resolved_at IS NOT NULL))
);
CREATE UNIQUE INDEX one_open_alert_condition ON alerts(code,entity_id) WHERE status IN ('OPEN','ACKNOWLEDGED');
CREATE INDEX alert_queue ON alerts(status,created_at,alert_id);
CREATE TABLE audit_logs (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor_id uuid REFERENCES operator_users(user_id) ON DELETE RESTRICT,
 action text NOT NULL, resource text NOT NULL, outcome text NOT NULL,
 correlation_id uuid NOT NULL, received_at timestamptz NOT NULL, details jsonb NOT NULL
);
CREATE INDEX audit_correlation ON audit_logs(correlation_id,received_at);
CREATE TABLE idempotency_records (
 actor_id uuid NOT NULL REFERENCES operator_users(user_id) ON DELETE RESTRICT,
 operation text NOT NULL, request_id uuid NOT NULL, request_hash char(64) NOT NULL,
 http_status smallint NOT NULL CHECK(http_status BETWEEN 200 AND 599),
 response_json jsonb NOT NULL, created_at timestamptz NOT NULL,
 PRIMARY KEY(actor_id,operation,request_id)
);
CREATE TABLE outbox (
 outbox_id uuid PRIMARY KEY, command_id uuid NOT NULL UNIQUE REFERENCES gate_commands(command_id) ON DELETE RESTRICT,
 payload jsonb NOT NULL, state text NOT NULL CHECK(state IN ('READY','ATTEMPTED','ACKED','SUPPRESSED','AMBIGUOUS')),
 run_id uuid NOT NULL, created_at timestamptz NOT NULL, attempted_at timestamptz
);
CREATE TABLE legacy_events (
 source_sha256 char(64) NOT NULL, source_table text NOT NULL, source_id text NOT NULL,
 data jsonb NOT NULL, imported_at timestamptz NOT NULL, PRIMARY KEY(source_sha256,source_table,source_id)
);
CREATE TABLE rate_limit_buckets (
 bucket_hash char(64) NOT NULL, operation text NOT NULL, window_start timestamptz NOT NULL,
 attempts integer NOT NULL CHECK(attempts>=0), PRIMARY KEY(bucket_hash,operation,window_start)
);
-- Seed exactly P01..P04 and ENTRY/EXIT in Alembic; app role may not INSERT/DELETE identity rows.
-- Migration role creates/revokes privileges and seeds UNKNOWN/untrusted atomically.
-- No default passwords, no active sessions, no fabricated sensor baseline.

-- RC2 required implementation boundary:
-- canonical_plate is ASCII-only [A-Za-z0-9 .-]{5,20}, uppercase, remove . - and space,
-- then require [A-Z0-9]{5,12}; DB stores exactly that canonical value.
-- Idempotency cache bodies contain receipts, never raw card/login/ticket tokens.
-- Rejected duplicate event attempts are append-only audit records, not overwrite of device_events.
-- No SQL migration or PostgreSQL validation was run in P01 RC2.
