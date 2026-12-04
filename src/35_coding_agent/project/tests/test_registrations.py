"""报名接口的校验、名额与折扣规则。"""


def test_registration_returns_201_with_discount(client):
    response = client.post("/events/1/registrations", json={"team_name": "数据组", "participants": 6})

    assert response.status_code == 201
    body = response.json()
    assert body["id"] == 1
    assert body["event_id"] == 1
    assert body["team_name"] == "数据组"
    assert body["participants"] == 6
    assert body["unit_price"] == 10.10
    assert body["discount_rate"] == 0.85


def test_participants_must_be_positive(client):
    response = client.post("/events/1/registrations", json={"team_name": "数据组", "participants": 0})

    assert response.status_code == 422


def test_registration_exceeding_capacity_returns_409(client):
    response = client.post("/events/2/registrations", json={"team_name": "大团队", "participants": 21})

    assert response.status_code == 409
