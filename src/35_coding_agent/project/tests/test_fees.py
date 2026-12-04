"""费用计算规则：合计金额四舍五入到分，恰好半分时进位。"""

from app.pricing import total_fee


def test_fee_without_discount_keeps_unit_price(client):
    response = client.post("/events/3/registrations", json={"team_name": "两人组", "participants": 2})

    assert response.status_code == 201
    assert response.json()["total_fee"] == 60.00


def test_group_discount_rounds_half_cent_up(client):
    """5 人享受八五折：10.10 × 5 × 0.85 = 42.925，应缴 42.93。"""
    response = client.post("/events/1/registrations", json={"team_name": "共学组", "participants": 5})

    assert response.status_code == 201
    assert response.json()["total_fee"] == 42.93


def test_small_team_discount_rounds_half_cent_up(client):
    """3 人享受九折：10.35 × 3 × 0.90 = 27.945，应缴 27.95。"""
    response = client.post("/events/2/registrations", json={"team_name": "三人组", "participants": 3})

    assert response.status_code == 201
    assert response.json()["total_fee"] == 27.95


def test_total_fee_rounds_half_cent_at_larger_quantity():
    """11 人享受八五折：10.10 × 11 × 0.85 = 94.435，应缴 94.44。"""
    assert total_fee(10.10, 11, 0.85) == 94.44
