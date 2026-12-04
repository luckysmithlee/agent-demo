"""活动查询接口的行为。"""


def test_list_events_returns_all_three(client):
    response = client.get("/events")

    assert response.status_code == 200
    assert [event["id"] for event in response.json()] == [1, 2, 3]


def test_unknown_event_returns_404(client):
    response = client.get("/events/999")

    assert response.status_code == 404
    assert response.json() == {"detail": "活动不存在"}
