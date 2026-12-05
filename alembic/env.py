from logging.config import fileConfig

# A model class only registers its table on Base.metadata once its module
# has actually been imported. Nothing else in the app imports every model
# module together, so without these, autogenerate sees an empty-ish
# metadata next to a fully-populated DB and proposes dropping every real
# table. Add new apps' model modules here as they're created.
import src.account.models  # noqa: F401
import src.audit.models  # noqa: F401
import src.auth.models  # noqa: F401
import src.event.models.event  # noqa: F401
import src.event.models.reservation  # noqa: F401
import src.ledger.models  # noqa: F401
import src.payment.models  # noqa: F401
import src.promo.models  # noqa: F401
import src.waitlist.models  # noqa: F401
import src.webhook.models  # noqa: F401
from alembic import context
from src.core.models import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


# Objects managed by hand-written migrations, which autogenerate can't model:
# the legacy "refunds" table, and and the expression indexes (search, and the event list's UTC sort order).
UNMANAGED = {("table", "refunds"), ("index", "ix_events_search_trgm"),
             ("index", "ix_events_starts_at_utc")}


def include_object(obj, name, type_, reflected, compare_to):
    return (type_, name) not in UNMANAGED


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
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:

    from sqlalchemy import create_engine

    from src.core.db import url

    connectable = create_engine(url)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
