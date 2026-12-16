import os

os.environ["ENV"] = "test"
os.environ["LOG_LEVEL"] = "WARNING"

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db import create_all, init_engine, session_scope  # noqa: E402
from app.models import User  # noqa: E402
from app.seed import seed  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    init_engine(f"sqlite:///{tmp_path / 'test.db'}")
    create_all()
    with session_scope() as db:
        seed(db)
    yield


@pytest.fixture
def users():
    with session_scope() as db:
        return {u.username: u for u in db.scalars(select(User))}
