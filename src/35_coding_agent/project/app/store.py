"""保存在进程内存中的活动和报名记录。"""

from .models import Event, Registration

_EVENTS = (
    Event(id=1, name="Python 共学", capacity=30, unit_price=10.10),
    Event(id=2, name="FastAPI 工作坊", capacity=20, unit_price=10.35),
    Event(id=3, name="年度技术分享", capacity=50, unit_price=30.00),
)

_registrations: list[Registration] = []


def reset() -> None:
    """清空报名记录，供测试或重启时恢复初始状态。"""
    _registrations.clear()


def events() -> list[Event]:
    return list(_EVENTS)


def get_event(event_id: int) -> Event | None:
    return next((event for event in _EVENTS if event.id == event_id), None)


def registrations_for(event_id: int) -> list[Registration]:
    return [item for item in _registrations if item.event_id == event_id]


def add_registration(registration: Registration) -> Registration:
    _registrations.append(registration)
    return registration


def next_id() -> int:
    return len(_registrations) + 1
