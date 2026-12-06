"""Extra databases on the test run's one PostgreSQL server."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from sqlalchemy import URL, create_engine, make_url, text

# Set by tests/conftest.py to the migrated template database on the run's server.
TEMPLATE_URL_ENV = "TEST_POSTGRES_TEMPLATE_URL"


@contextmanager
def scratch_database(prefix: str) -> Iterator[URL]:
    """An empty database for a service that keeps its own schema, dropped on exit."""
    template_url = make_url(os.environ[TEMPLATE_URL_ENV])
    name = f"{prefix}_{uuid4().hex}"
    admin_engine = create_engine(template_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        try:
            yield template_url.set(database=name)
        finally:
            with admin_engine.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin_engine.dispose()
