import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from shared_goals_instance.app import create_app


@pytest.fixture()
def client(tmp_path) -> Iterator[TestClient]:
    database_url = f"sqlite:///{tmp_path / 'shared_goals_test.db'}"
    previous_seed_flag = os.environ.get("SHARED_GOALS_ENABLE_SEED_ENDPOINT")
    os.environ["SHARED_GOALS_ENABLE_SEED_ENDPOINT"] = "1"
    app = create_app(database_url=database_url)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        if previous_seed_flag is None:
            os.environ.pop("SHARED_GOALS_ENABLE_SEED_ENDPOINT", None)
        else:
            os.environ["SHARED_GOALS_ENABLE_SEED_ENDPOINT"] = previous_seed_flag
