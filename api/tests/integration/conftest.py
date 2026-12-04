import pytest


@pytest.fixture(scope="session", autouse=True)
def integration_tests_use_the_test_database(test_database):
    """Every integration test runs against the migrated PostgreSQL test database."""
