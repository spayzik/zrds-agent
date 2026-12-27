from alembic import context
from sqlalchemy import create_engine

from app.db import url

with create_engine(
    url().replace("postgresql://", "postgresql+psycopg://")
).begin() as connection:
    context.configure(connection=connection)
    context.run_migrations()
