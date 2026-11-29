"""Frozen RC2 schema + seed + implementation guards; isolated test DB only."""
from pathlib import Path
from uuid import uuid4
import hashlib
from alembic import op
from sqlalchemy import text
revision='0001_rc2';down_revision=None;branch_labels=None;depends_on=None
def upgrade():
 root=Path(__file__).resolve().parents[1]
 sql=(root/'schema_rc2.sql').read_bytes()
 if hashlib.sha256(sql).hexdigest()!='88a6c9857b85c3d590c5e439bb87d37bbe2a0d4bee1f3d7b8d158cd120244161':raise RuntimeError('Frozen RC2 DDL checksum mismatch')
 bind=op.get_bind();bind.exec_driver_sql(sql.decode('utf-8'),execution_options={'no_parameters':True})
 bind.execute(text("INSERT INTO sp_v3.runtime_state VALUES (1,:run,:stream,0,clock_timestamp())"),{'run':uuid4(),'stream':uuid4()})
 bind.exec_driver_sql("INSERT INTO sp_v3.devices(device_id,mode_epoch,state,last_seq,max_observed_seq) VALUES ('esp32-01',0,'UNKNOWN',0,0)")
 for slot in ('P01','P02','P03','P04'):
  bind.execute(text("INSERT INTO sp_v3.parking_slots VALUES (:slot,'esp32-01','UNKNOWN',false,NULL,0)"),{'slot':slot})
 for gate in ('ENTRY','EXIT'):
  bind.execute(text("INSERT INTO sp_v3.gate_devices VALUES (:gate,'esp32-01','UNKNOWN',false,false,NULL,NULL,0)"),{'gate':gate})
 bind.exec_driver_sql((root/'guards.sql').read_text(encoding='utf-8'),execution_options={'no_parameters':True})
def downgrade():
 op.execute('DROP SCHEMA sp_v3 CASCADE')
