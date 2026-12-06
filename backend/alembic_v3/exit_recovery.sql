-- Explicit ADMIN dispositions. Neither branch replays the old OPEN.
ALTER TABLE sp_v3_ext.gate_recoveries
 ADD COLUMN disposition text NOT NULL DEFAULT 'ENTRY_PARKED'
 CHECK(disposition IN ('ENTRY_PARKED','RETRY_EXIT','COMPLETE_EXIT')),
 ADD COLUMN card_verified boolean NOT NULL DEFAULT false,
 ADD COLUMN location_confirmed boolean NOT NULL DEFAULT false;

CREATE FUNCTION sp_v3_ext.exit_recovery_current(v sp_v3_ext.gate_recoveries)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
 SELECT EXISTS (
  SELECT 1 FROM sp_v3.parking_sessions s
  JOIN sp_v3.gate_devices g ON g.gate_id='EXIT' AND g.owner_session_id=s.session_id
  JOIN sp_v3.gate_commands o ON o.command_id=g.current_open_command_id
  JOIN sp_v3.cards c ON c.card_id=s.card_id AND c.status='ACTIVE'
  JOIN sp_v3.parking_slots p ON p.slot_id=s.slot_id AND p.trusted
  JOIN sp_v3.devices d ON d.device_id=p.device_id AND d.state='ONLINE'
  JOIN sp_v3.runtime_state r ON r.singleton=1
  JOIN sp_v3.operator_users u ON u.user_id=v.verified_by AND u.active AND u.role='ADMIN'
  WHERE v.disposition IN ('RETRY_EXIT','COMPLETE_EXIT') AND v.gate_id='EXIT'
   AND v.card_verified AND v.location_confirmed AND s.session_id=v.session_id
   AND s.state='RECOVERY' AND s.recovery_from_state='EXIT_PENDING' AND s.entry_at IS NOT NULL
   AND s.revision=v.prior_revision AND o.command_id=v.original_open_id
   AND o.session_id=s.session_id AND o.gate_id='EXIT' AND o.action='OPEN' AND o.state<>'PENDING'
   AND p.occupancy=CASE v.disposition WHEN 'RETRY_EXIT' THEN 'OCCUPIED' ELSE 'EMPTY' END
   AND p.received_at>clock_timestamp()-interval '30 seconds'
   AND d.last_seen>clock_timestamp()-interval '30 seconds'
   AND v.context=jsonb_build_object('boot_id',d.boot_id::text,'connection_id',d.connection_id::text,'run_id',r.run_id::text,'mode_epoch',d.mode_epoch)
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE session_id=s.session_id AND state='PENDING')
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_devices WHERE gate_id<>'EXIT' AND owner_session_id=s.session_id)
 );
$$;

CREATE FUNCTION sp_v3_ext.exit_recovery_closure_valid(sid uuid,opened uuid)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
 SELECT EXISTS (
  SELECT 1 FROM sp_v3_ext.gate_recoveries v
  JOIN sp_v3_ext.gate_recovery_events obs ON obs.event_id=v.sensor_event_id AND obs.outcome='SENSOR_CLEAR'
  JOIN sp_v3_ext.gate_recovery_events ack ON ack.event_id=v.closed_event_id AND ack.outcome='CLOSED_ACK'
  JOIN sp_v3.parking_sessions s ON s.session_id=v.session_id
  JOIN sp_v3.parking_slots p ON p.slot_id=s.slot_id AND p.trusted
  JOIN sp_v3.gate_commands o ON o.command_id=v.original_open_id AND o.session_id=s.session_id AND o.gate_id='EXIT' AND o.action='OPEN' AND o.state<>'PENDING'
  JOIN sp_v3.cards c ON c.card_id=s.card_id AND c.status='ACTIVE'
  JOIN sp_v3.devices d ON d.device_id=p.device_id AND d.state='ONLINE'
  JOIN sp_v3.runtime_state r ON r.singleton=1
  JOIN sp_v3.operator_users u ON u.user_id=v.verified_by AND u.active AND u.role='ADMIN'
  WHERE v.session_id=sid AND v.original_open_id=opened AND v.gate_id='EXIT'
   AND v.disposition IN ('RETRY_EXIT','COMPLETE_EXIT') AND v.card_verified AND v.location_confirmed
   AND v.state='CLOSED' AND s.state='RECOVERY' AND s.recovery_from_state='EXIT_PENDING'
   AND s.revision=v.prior_revision AND s.entry_at IS NOT NULL
   AND p.occupancy=CASE v.disposition WHEN 'RETRY_EXIT' THEN 'OCCUPIED' ELSE 'EMPTY' END
   AND p.received_at>clock_timestamp()-interval '30 seconds' AND d.last_seen>clock_timestamp()-interval '30 seconds'
   AND v.context=jsonb_build_object('boot_id',d.boot_id::text,'connection_id',d.connection_id::text,'run_id',r.run_id::text,'mode_epoch',d.mode_epoch)
   AND obs.recovery_id=v.recovery_id AND ack.recovery_id=v.recovery_id
   AND obs.received_at=v.sensor_at AND v.sensor_at>=v.created_at AND v.sensor_at<v.expires_at
   AND v.attempted_at>=v.sensor_at AND v.attempted_at<v.sensor_at+interval '5 seconds'
   AND v.publish_entered_at>=v.attempted_at AND v.publish_entered_at<v.command_deadline
   AND v.closed_at=ack.received_at AND v.closed_at>=v.publish_entered_at AND v.closed_at<v.command_deadline
   AND v.closed_at>clock_timestamp()-interval '10 seconds'
   AND obs.payload->>'schema_version'='gate-recovery/2' AND ack.payload->>'schema_version'='gate-recovery/2'
   AND obs.topic='smartparking/group21/v3/ext/gate-recovery/v2/gates/EXIT/observation'
   AND ack.topic='smartparking/group21/v3/ext/gate-recovery/v2/gates/EXIT/ack'
   AND obs.payload->>'presence'='CLEAR' AND obs.payload->>'safety'='CLEAR' AND obs.payload->>'status'='READY'
   AND ack.payload->>'presence'='CLEAR' AND ack.payload->>'safety'='CLEAR' AND ack.payload->>'status'='CLOSED'
   AND NOT EXISTS (
    SELECT 1 FROM (VALUES ('command_id',v.command_id::text),('session_id',sid::text),('gate_id','EXIT'),
      ('challenge_id',v.challenge_id::text),('recovery_id',v.recovery_id::text),('device_id','esp32-01'),
      ('boot_id',v.context->>'boot_id'),('connection_id',v.context->>'connection_id'),
      ('run_id',v.context->>'run_id'),('mode_epoch',v.context->>'mode_epoch')) expected(k,val)
    WHERE obs.payload->>k IS DISTINCT FROM val OR ack.payload->>k IS DISTINCT FROM val
   )
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE gate_id='EXIT' AND state='PENDING')
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_devices WHERE gate_id<>'EXIT' AND owner_session_id=sid)
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE gate_id='EXIT' AND action='OPEN' AND created_at>v.created_at)
 );
$$;
REVOKE EXECUTE ON FUNCTION sp_v3_ext.exit_recovery_current(sp_v3_ext.gate_recoveries),sp_v3_ext.exit_recovery_closure_valid(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sp_v3_ext.exit_recovery_current(sp_v3_ext.gate_recoveries),sp_v3_ext.exit_recovery_closure_valid(uuid,uuid) TO sp_v3_app;
