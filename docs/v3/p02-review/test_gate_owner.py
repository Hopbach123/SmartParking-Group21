from uuid import uuid4, UUID
from datetime import timedelta
import pytest
from sqlalchemy.exc import IntegrityError
from app.v3.models import GateCommand, GateDevice, ParkingSession
from tests_v3.test_postgres import card, new_session
pytest_plugins=['tests_v3.conftest']
def test_wrong_gate_owner_must_reject_command(ready):
 owner, app, repo, actor=ready
 token,_=card(repo,actor,1)
 result=repo.reserve_entry(actor,uuid4(),'51A11111',token)
 assert result.status==202
 first_id=UUID(result.body['session_id'])
 with owner.transaction() as s:
  cmd=s.get(GateCommand,UUID(result.body['command_id']))
  cmd.state='CONFIRMED';cmd.ack_at=cmd.created_at+timedelta(milliseconds=1);cmd.terminal_at=cmd.ack_at;cmd.dispatch_state='ACKED'
  context={k:getattr(cmd,k) for k in ('run_id','mode_epoch','boot_id','connection_id','created_at','deadline_at')}
 _,cid=card(repo,actor,2)
 second_id=new_session(owner,actor,cid,'51A22222','P02')
 with owner.transaction() as s:
  row=s.get(ParkingSession,second_id);row.state='RESERVED';s.flush();row.state='ENTRY_PENDING'
 with app.transaction() as s:assert s.get(GateDevice,'ENTRY').owner_session_id==first_id
 with pytest.raises(IntegrityError):
  with app.transaction() as s:
   s.add(GateCommand(command_id=uuid4(),gate_id='ENTRY',session_id=second_id,action='OPEN',state='PENDING',dispatch_state='READY',terminal_at=None,request_hash='a'*64,clear_event_id=None,parent_open_command_id=None,ack_at=None,error_code=None,**context))
