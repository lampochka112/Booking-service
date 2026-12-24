from datetime import datetime, timezone
from typing import Annotated
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, EmailStr, Field

# Вход: только время с часовым поясом, внутри переводим в UTC.
InTime = Annotated[AwareDatetime, AfterValidator(lambda d: d.astimezone(timezone.utc).replace(tzinfo=None))]
OutTime = Annotated[datetime, AfterValidator(lambda d: d.replace(tzinfo=timezone.utc))]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)


class UserOut(Out):
    id: int
    email: str
    name: str


class MeOut(UserOut):
    is_admin: bool
    calendar_token: str


class ResourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: str = Field(min_length=1, max_length=50)
    description: str = ""
    responsible_id: int | None = None


class ResourceOut(Out, ResourceIn):
    id: int


class BookingIn(BaseModel):
    resource_id: int
    title: str = Field(min_length=1, max_length=200)
    start: InTime
    end: InTime
    participant_ids: list[int] = []


class BookingOut(Out):
    id: int
    resource_id: int
    owner_id: int
    title: str
    start: OutTime
    end: OutTime
    participants: list[UserOut]


class Slot(Out):
    start: OutTime
    end: OutTime


class NotificationOut(Out):
    id: int
    text: str
    created_at: OutTime
    is_read: bool
