from alembic import context
from sqlalchemy import create_engine
from backend.config import postgres_url
from backend.db import Base

if context.is_offline_mode():
    context.configure(url=postgres_url(), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(postgres_url(), hide_parameters=True).connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
