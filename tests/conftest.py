import os
import shutil

os.environ["NEXTROLE_DATABASE_URL"] = "sqlite:///./test-nextrole.db"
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


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
