import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Runtime configuration: explicit DATABASE_URL wins; otherwise use the same
# dotenv-aware settings object as the application.
url = os.environ.get("DATABASE_URL")
if not url:
    from app.config import settings
    url = settings.database_url
if url:
    # alembic runs sync; adapt async drivers
    url = url.replace("postgresql+asyncpg://", "postgresql://").replace("sqlite+aiosqlite:///", "sqlite:///")
    config.set_main_option("sqlalchemy.url", url)

from app.database import Base  # noqa: E402
from app import models  # noqa: E402,F401  (ensures tables are registered)

target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(url=config.get_main_option("sqlalchemy.url"),
                      target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.", poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
