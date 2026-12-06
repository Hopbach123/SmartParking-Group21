"""Read-only business checkpoint for image-only browser tests."""
import json
from pathlib import Path
import sys,tempfile
from sqlalchemy.engine import make_url
import psycopg
run=sys.argv[1]
cfg=json.loads((Path(tempfile.gettempdir())/('spv3-demo-'+run)/'backend.secret.json').read_text(encoding='utf8'))
url=make_url(cfg['database_url'])
assert url.host=='127.0.0.1' and url.port==55432 and url.database=='spv3_test_wokwi_'+run
with psycopg.connect(host=url.host,port=url.port,dbname=url.database,user=url.username,password=url.password,
                     options='-c default_transaction_read_only=on') as db:
    assert db.execute('select session_user,current_user,current_setting(\'transaction_read_only\')').fetchone()==('sp_v3_app','sp_v3_app','on')
    print(json.dumps(dict(sessions=db.execute('select session_id,state,slot_id,card_id from sp_v3.parking_sessions order by session_id').fetchall(),
        commands=db.execute('select command_id,state,dispatch_state from sp_v3.gate_commands order by command_id').fetchall(),
        gates=db.execute('select gate_id,state,owner_session_id from sp_v3.gate_devices order by gate_id').fetchall(),
        pool=db.execute('select card_id,state from sp_v3_ext.pool_cards order by card_id').fetchall()),default=str))
