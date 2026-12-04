"""测试共用装配：每个测试独享一个已清空报名记录的客户端。"""

import pytest
from fastapi.testclient import TestClient

from app import store
from app.main import app


@pytest.fixture
def client():
    store.reset()
    with TestClient(app) as test_client:
        yield test_client
