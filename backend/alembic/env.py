import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# Ensure the app package is importable when Alembic is invoked from the
# `backend/` directory (the normal case) or elsewhere.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import get_settings  # noqa: E402
from app.core.database import Base  # noqa: E402

# Import every module's models so they register their tables on
# Base.metadata before autogenerate/target_metadata is evaluated. As new
# modules (Providers, Pharmacy, ...) are added, import their models here
# too.
from app.core import models as core_models  # noqa: E402,F401
from app.modules.identity.domain import models as identity_models  # noqa: E402,F401
from app.modules.onboarding.domain import models as onboarding_models  # noqa: E402,F401
from app.modules.providers.domain import models as providers_models  # noqa: E402,F401
from app.modules.appointments.domain import models as appointments_models  # noqa: E402,F401
from app.modules.screening.domain import models as screening_models  # noqa: E402,F401
from app.modules.screening_runtime.domain import models as screening_runtime_models  # noqa: E402,F401
from app.modules.screening_definitions.domain import models as screening_definitions_models  # noqa: E402,F401
from app.modules.consultations.domain import models as consultations_models  # noqa: E402,F401
from app.modules.prescriptions.domain import models as prescriptions_models  # noqa: E402,F401
from app.modules.pharmacies.domain import models as pharmacies_models  # noqa: E402,F401
from app.modules.orders.domain import models as orders_models  # noqa: E402,F401
from app.modules.nutrition.domain import models as nutrition_models  # noqa: E402,F401

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Override the URL from alembic.ini with the one from our app settings
# (single source of truth — see backend/.env).
config.set_main_option("sqlalchemy.url", get_settings().database_url)

target_metadata = Base.metadata

# --- Hand-maintained database objects excluded from autogenerate ---------------
#
# A few objects exist in the database but deliberately have no declarative
# counterpart on `Base.metadata`, because SQLAlchemy's declarative layer
# cannot express them. Autogenerate compares the database against the models
# and therefore proposes *dropping* them on every run. Left unfiltered, a
# future `alembic revision --autogenerate` silently emits DDL that deletes a
# live constraint — and `alembic check` can never be a CI gate.
#
# Every name here must be created by raw SQL in a migration and documented at
# its creation site. Add to this set only for objects that genuinely cannot be
# declared on the model; anything declarable belongs on the model instead.
HAND_MAINTAINED_INDEXES = {
    # COALESCE-based partial unique index enforcing "one open engagement per
    # patient/dependant/nutritionist/programme/purpose" (Nutrition spec 23.2).
    # Created in alembic/versions/10a93276c24b_nutrition_module_schema.py.
    # Dropping it would silently disable NUTRITION_ENGAGEMENT_ALREADY_EXISTS.
    "ux_nutrition_open_engagement_scope",
}


def include_object(object_, name, type_, reflected, compare_to):
    """Filter hand-maintained objects out of autogenerate comparison.

    Called by Alembic for each schema object considered during autogenerate
    and `alembic check`. Returning False excludes the object from comparison
    entirely, so it is neither created nor dropped by generated migrations.
    """
    if type_ == "index" and name in HAND_MAINTAINED_INDEXES:
        return False
    return True


# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
