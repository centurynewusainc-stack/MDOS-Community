import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import settings
from app.database import Base
import app.models  # registers metadata

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata

LEGACY_TABLES = {
    "ai_usage_logs",
    "chat_sessions",
    "chat_messages",
    "departments",
    "kb_items",
    "knowledge_bases",
    "org_members",
    "project_spaces",
}


def include_object(obj, name, type_, reflected, compare_to):
    # Historical tables remain readable in upgraded installations but are not
    # part of new installations and must never be auto-dropped.
    if type_ == "table" and reflected and compare_to is None and name in LEGACY_TABLES:
        return False
    return True

# Alembic must follow the same environment configuration as the application.
# Keeping credentials in alembic.ini caused local and SaaS schemas to drift.
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))

def run_migrations_offline():
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction(): context.run_migrations()

def do_run_migrations(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        # Application-side defaults intentionally coexist with database
        # defaults from historical migrations. Alembic's default is to avoid
        # comparing them because PostgreSQL normalizes equivalent expressions
        # differently; schema shape remains fully compared below.
        compare_server_default=False,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations():
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online():
    asyncio.run(run_async_migrations())

if context.is_offline_mode(): run_migrations_offline()
else: run_migrations_online()
