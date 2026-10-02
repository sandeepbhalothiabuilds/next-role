import os
import shutil
from pathlib import Path

TEST_DATABASE_PATH = Path(f"./test-nextrole-{os.getpid()}.db").resolve()
# A fixed SQLite filename lets an accidental second pytest invocation race the
# first one while it is dropping/seeding tables.  Keep every process isolated
# so a parallel run is deterministic and cannot destroy another run's state.
os.environ["NEXTROLE_DATABASE_URL"] = f"sqlite:///{TEST_DATABASE_PATH.as_posix()}"
os.environ["NEXTROLE_SEED_DEMO"] = "true"
os.environ["MISTRAL_API_KEY"] = ""
os.environ["NEXTROLE_ARTIFACT_ROOT"] = "./test-artifacts"

import pytest
from fastapi.testclient import TestClient

from apps.api.nextrole.db import Base, engine, init_db
from apps.api.nextrole.main import app


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.drop_all(engine)
    init_db(seed=True)
    yield
    shutil.rmtree("test-artifacts", ignore_errors=True)


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
    try:
        TEST_DATABASE_PATH.unlink()
    except FileNotFoundError:
        pass


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
