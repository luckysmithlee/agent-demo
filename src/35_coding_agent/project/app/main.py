"""FastAPI 应用：查询活动并以团队为单位报名。"""

from fastapi import FastAPI, HTTPException, status

from . import store
from .models import Event, Registration, RegistrationRequest
from .pricing import discount_rate, total_fee

app = FastAPI(title="协会活动报名 API", version="0.1.0")


@app.get("/events", response_model=list[Event])
def list_events() -> list[Event]:
    """返回全部可报名的活动。"""
    return store.events()


@app.get("/events/{event_id}", response_model=Event)
def get_event(event_id: int) -> Event:
    """按 ID 查询活动；不存在时返回 404。"""
    event = store.get_event(event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "活动不存在")
    return event


@app.post("/events/{event_id}/registrations", response_model=Registration, status_code=status.HTTP_201_CREATED)
def register(event_id: int, request: RegistrationRequest) -> Registration:
    """为团队报名：检查剩余名额，按人数计算团体折扣后的费用。"""
    event = store.get_event(event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "活动不存在")
    taken = sum(item.participants for item in store.registrations_for(event_id))
    if taken + request.participants > event.capacity:
        raise HTTPException(status.HTTP_409_CONFLICT, "名额不足")
    rate = discount_rate(request.participants)
    return store.add_registration(
        Registration(
            id=store.next_id(),
            event_id=event_id,
            team_name=request.team_name,
            participants=request.participants,
            unit_price=event.unit_price,
            discount_rate=rate,
            total_fee=total_fee(event.unit_price, request.participants, rate),
        )
    )
