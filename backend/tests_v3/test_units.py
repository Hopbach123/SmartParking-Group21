from pathlib import Path
import hashlib
import pytest
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects import postgresql
from app.v3.models import Base,NON_TERMINAL
from app.v3.repository import canonical_plate,token_digest
from app.v3.database import validate_test_url

def test_models_compile_and_exact_table_set():
 assert len(Base.metadata.tables)==19
 for table in Base.metadata.sorted_tables:assert 'CREATE TABLE' in str(CreateTable(table).compile(dialect=postgresql.dialect()))
 assert 'RECOVERY'in NON_TERMINAL and 'COMPLETED'not in NON_TERMINAL
def test_plate_contract():
 assert canonical_plate(' 51a-123.45 ')==canonical_plate('51A12345')
 for value in ('51Ａ12345','51A\n12345','51A/12345'):
  with pytest.raises(ValueError):canonical_plate(value)
def test_token_digest_no_secret_echo():
 assert token_digest('A'*43)==hashlib.sha256(('A'*43).encode()).hexdigest()
 with pytest.raises(ValueError,match='INVALID_CARD_TOKEN'):token_digest('not-a-token')
def test_only_isolated_postgres_urls():
 for value in ('sqlite:///real.db','postgresql+psycopg://u:p@broker.hivemq.com/spv3_test_x','postgresql+psycopg://u:p@127.0.0.1/production'):
  with pytest.raises(ValueError):validate_test_url(value)
def test_no_v1_main_wiring():
 main=(Path(__file__).resolve().parents[1]/'app/main.py').read_text(encoding='utf-8')
 assert 'app.v3' not in main
