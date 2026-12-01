"""数据列表默认分页契约测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_data_list_apis_default_to_page_size_ten() -> None:
    client = TestClient(app)

    tasks = client.get("/api/v2/tasks")
    assert tasks.status_code == 200
    assert tasks.json()["page_size"] == 10

    users = client.get("/api/v1/users")
    assert users.status_code == 200
    assert users.json()["page_size"] == 10
