from alembic import context
from app.v3.models import Base
connection=context.config.attributes.get('connection')
if connection is None:raise RuntimeError('Use app.v3.database.Database(test_url, app_role=False).migrate(); no implicit URLs')
if not connection.dialect.name=='postgresql':raise RuntimeError('PostgreSQL is required')
context.configure(connection=connection,target_metadata=Base.metadata,include_schemas=True,version_table_schema="public")
with context.begin_transaction():context.run_migrations()
