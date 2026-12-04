"""活动与报名的 Pydantic 模型。"""

from pydantic import BaseModel, Field


class Event(BaseModel):
    """一场可报名的活动；unit_price 是每人费用（元）。"""

    id: int
    name: str
    capacity: int
    unit_price: float = Field(gt=0)


class RegistrationRequest(BaseModel):
    """一次团体报名请求：团队名称和占用名额的人数。"""

    team_name: str = Field(min_length=1, max_length=40)
    participants: int = Field(ge=1, le=50)


class Registration(BaseModel):
    """报名结果，total_fee 是按团体折扣计算后的应缴费用（元）。"""

    id: int
    event_id: int
    team_name: str
    participants: int
    unit_price: float
    discount_rate: float
    total_fee: float
