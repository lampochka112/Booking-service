import os
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Response
from fastapi.responses import HTMLResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session
from . import schemas as s
from .auth import admin, check_password, current_user, hash_password, make_token
from .db import Base, SessionLocal, engine, get_db
from .models import Booking, Notification, Resource, User, now
from .notify import notify


@asynccontextmanager
async def lifespan(_):
    Base.metadata.create_all(engine)
    email, password = os.getenv("ADMIN_EMAIL"), os.getenv("ADMIN_PASSWORD")
    if email and password:
        with SessionLocal.begin() as db:
            if not db.scalar(select(User).where(User.email == email.lower())):
                db.add(User(email=email.lower(), name="Admin", is_admin=True,
                            password_hash=hash_password(password)))
    yield


app = FastAPI(title="Бронирование общих ресурсов", lifespan=lifespan)


def get_or_404(db: Session, model, id_: int):
    obj = db.get(model, id_)
    if not obj or getattr(obj, "is_active", True) is False or getattr(obj, "cancelled", False):
        raise HTTPException(404, "Не найдено")
    return obj


# --- Сайт ---
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def site():
    page = (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
    return page.replace('data-api="0"', 'data-api="1"', 1)


# --- Пользователи ---
@app.post("/auth/register", response_model=s.MeOut, status_code=201)
def register(data: s.UserIn, db: Session = Depends(get_db)):
    email = data.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Email уже зарегистрирован")
    user = User(email=email, name=data.name, password_hash=hash_password(data.password))
    db.add(user)
    db.commit()
    return user


@app.post("/auth/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == form.username.lower()))
    if not user or not check_password(form.password, user.password_hash):
        raise HTTPException(401, "Неверный email или пароль")
    return {"access_token": make_token(user), "token_type": "bearer"}


@app.get("/users/me", response_model=s.MeOut)
def me(user: User = Depends(current_user)):
    return user


@app.get("/users", response_model=list[s.UserOut])
def users(_: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(User).order_by(User.name)).all()


# --- Ресурсы ---
def check_responsible(db: Session, user_id: int | None):
    if user_id is not None and not db.get(User, user_id):
        raise HTTPException(422, "Ответственный не найден")


@app.get("/resources", response_model=list[s.ResourceOut])
def resources(type: str | None = None, _: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(Resource).where(Resource.is_active)
    if type:
        query = query.where(Resource.type == type)
    return db.scalars(query).all()


@app.post("/resources", response_model=s.ResourceOut, status_code=201)
def create_resource(data: s.ResourceIn, _: User = Depends(admin), db: Session = Depends(get_db)):
    check_responsible(db, data.responsible_id)
    resource = Resource(**data.model_dump())
    db.add(resource)
    db.commit()
    return resource


@app.put("/resources/{resource_id}", response_model=s.ResourceOut)
def update_resource(resource_id: int, data: s.ResourceIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    resource = get_or_404(db, Resource, resource_id)
    if not (user.is_admin or resource.responsible_id == user.id):
        raise HTTPException(403, "Нет прав на ресурс")
    if not user.is_admin and data.responsible_id != resource.responsible_id:
        raise HTTPException(403, "Ответственного назначает администратор")
    check_responsible(db, data.responsible_id)
    for key, value in data.model_dump().items():
        setattr(resource, key, value)
    db.commit()
    return resource


@app.delete("/resources/{resource_id}", status_code=204)
def delete_resource(resource_id: int, tasks: BackgroundTasks, _: User = Depends(admin),
                    db: Session = Depends(get_db)):
    resource = get_or_404(db, Resource, resource_id)
    resource.is_active = False  # мягкое удаление: история сохраняется
    query = select(Booking).where(Booking.resource_id == resource_id, Booking.end > now(), ~Booking.cancelled)
    for booking in db.scalars(query):
        booking.cancelled = True
        notify(db, tasks, booking, "отменено (ресурс удалён)")
    db.commit()


def busy(db: Session, resource_id: int, start, end, skip_id: int | None = None):
    """Пересечение полуинтервалов [start, end): встречи встык разрешены."""
    query = select(Booking).where(Booking.resource_id == resource_id, ~Booking.cancelled,
                                  Booking.start < end, Booking.end > start)
    if skip_id:
        query = query.where(Booking.id != skip_id)
    return db.scalars(query.order_by(Booking.start)).all()


# --- Календарь ---
@app.get("/resources/{resource_id}/availability")
def availability(resource_id: int, start: s.InTime, end: s.InTime,
                 _: User = Depends(current_user), db: Session = Depends(get_db)):
    get_or_404(db, Resource, resource_id)
    if not timedelta(0) < end - start <= timedelta(days=62):
        raise HTTPException(422, "Период должен быть от 0 до 62 дней")
    taken = busy(db, resource_id, start, end)
    free, cursor = [], start
    for booking in taken:
        if booking.start > cursor:
            free.append({"start": cursor, "end": booking.start})
        cursor = max(cursor, booking.end)
    if cursor < end:
        free.append({"start": cursor, "end": end})
    slots = lambda items: [s.Slot.model_validate(i) for i in items]
    return {"busy": slots(taken), "free": slots(free)}


@app.get("/bookings", response_model=list[s.BookingOut])
def calendar(start: s.InTime, end: s.InTime, resource_id: int | None = None,
             _: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(Booking).where(~Booking.cancelled, Booking.start < end, Booking.end > start)
    if resource_id:
        query = query.where(Booking.resource_id == resource_id)
    return db.scalars(query.order_by(Booking.start)).all()


# --- Бронирования ---
def fill(db: Session, booking: Booking, data: s.BookingIn):
    get_or_404(db, Resource, data.resource_id)
    if data.end <= data.start:
        raise HTTPException(422, "Окончание должно быть позже начала")
    if data.start < now():
        raise HTTPException(422, "Нельзя бронировать прошедшее время")
    conflicts = busy(db, data.resource_id, data.start, data.end, booking.id)
    if conflicts:
        raise HTTPException(409, {
            "message": "Ресурс уже забронирован на это время",
            "busy": [s.Slot.model_validate(c).model_dump(mode="json") for c in conflicts]})
    ids = set(data.participant_ids)
    people = db.scalars(select(User).where(User.id.in_(ids))).all()
    if len(people) != len(ids):
        raise HTTPException(422, "Участник не найден")
    for key, value in data.model_dump(exclude={"participant_ids"}).items():
        setattr(booking, key, value)
    booking.participants = list(people)


def editable(db: Session, booking_id: int, user: User) -> Booking:
    booking = get_or_404(db, Booking, booking_id)
    if not (user.is_admin or user.id in (booking.owner_id, booking.resource.responsible_id)):
        raise HTTPException(403, "Нет прав на бронирование")
    return booking


@app.post("/bookings", response_model=s.BookingOut, status_code=201)
def create_booking(data: s.BookingIn, tasks: BackgroundTasks, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    booking = Booking(owner_id=user.id)
    with db.no_autoflush:
        fill(db, booking, data)
    db.add(booking)
    db.flush()
    db.refresh(booking, ["resource"])
    notify(db, tasks, booking, "создано")
    db.commit()
    return booking


@app.put("/bookings/{booking_id}", response_model=s.BookingOut)
def update_booking(booking_id: int, data: s.BookingIn, tasks: BackgroundTasks,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    booking = editable(db, booking_id, user)
    with db.no_autoflush:
        fill(db, booking, data)
    db.flush()
    db.refresh(booking, ["resource"])
    notify(db, tasks, booking, "изменено")
    db.commit()
    return booking


@app.delete("/bookings/{booking_id}", status_code=204)
def cancel_booking(booking_id: int, tasks: BackgroundTasks, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    booking = editable(db, booking_id, user)
    booking.cancelled = True
    notify(db, tasks, booking, "отменено")
    db.commit()


# --- Уведомления ---
@app.get("/notifications", response_model=list[s.NotificationOut])
def notifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(Notification).where(Notification.user_id == user.id)
    return db.scalars(query.order_by(Notification.id.desc()).limit(100)).all()


@app.post("/notifications/{notification_id}/read", status_code=204)
def read_notification(notification_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = get_or_404(db, Notification, notification_id)
    if item.user_id != user.id:
        raise HTTPException(404, "Не найдено")
    item.is_read = True
    db.commit()


# --- Синхронизация с календарями (подписка по iCalendar) ---
def esc(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@app.get("/calendar/{token}.ics")
def ics(token: str, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.calendar_token == token))
    if not user:
        raise HTTPException(404, "Не найдено")
    query = select(Booking).where(
        ~Booking.cancelled,
        (Booking.owner_id == user.id) | Booking.participants.any(User.id == user.id))
    fmt = "%Y%m%dT%H%M%SZ"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//booking-service//RU"]
    for b in db.scalars(query):
        lines += ["BEGIN:VEVENT", f"UID:booking-{b.id}@booking-service", f"DTSTAMP:{now():{fmt}}",
                  f"DTSTART:{b.start:{fmt}}", f"DTEND:{b.end:{fmt}}",
                  f"SUMMARY:{esc(b.title)}", f"LOCATION:{esc(b.resource.name)}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return Response("\r\n".join(lines) + "\r\n", media_type="text/calendar")
