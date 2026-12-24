import os, tempfile
os.environ.update(DATABASE_URL=f"sqlite:///{tempfile.mkdtemp()}/test.db",
                  ADMIN_EMAIL="admin@example.com", ADMIN_PASSWORD="admin-password")
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from app.main import app


def login(c, email, password):
    r = c.post("/auth/login", data={"username": email, "password": password})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_booking_flow():
    with TestClient(app) as c:
        admin = login(c, "admin@example.com", "admin-password")
        uid = c.post("/auth/register", json={"email": "u@example.com", "name": "U", "password": "password123"}).json()["id"]
        user = login(c, "u@example.com", "password123")
        assert c.post("/resources", json={"name": "A", "type": "room"}, headers=user).status_code == 403
        rid = c.post("/resources", json={"name": "Зал", "type": "room"}, headers=admin).json()["id"]

        def book(start, end):
            return c.post("/bookings", headers=user, json={
                "resource_id": rid, "title": "Встреча", "participant_ids": [uid],
                "start": f"2030-01-10T{start}:00+03:00", "end": f"2030-01-10T{end}:00+03:00"})

        first = book("10:00", "11:00")
        assert first.status_code == 201
        assert book("10:30", "11:30").status_code == 409
        assert book("11:00", "12:00").status_code == 201  # встык можно
        with ThreadPoolExecutor(8) as pool:
            codes = list(pool.map(lambda _: book("15:00", "16:00").status_code, range(8)))
        assert codes.count(201) == 1 and codes.count(409) == 7

        period = {"start": "2030-01-10T00:00:00Z", "end": "2030-01-11T00:00:00Z"}
        data = c.get(f"/resources/{rid}/availability", params=period, headers=user).json()
        assert len(data["busy"]) == 3 and data["free"]
        assert c.get("/notifications", headers=user).json()
        token = c.get("/users/me", headers=user).json()["calendar_token"]
        assert "DTSTART:20300110T070000Z" in c.get(f"/calendar/{token}.ics").text
        assert c.delete(f"/bookings/{first.json()['id']}", headers=user).status_code == 204
        assert book("10:00", "11:00").status_code == 201
        assert c.delete(f"/resources/{rid}", headers=admin).status_code == 204
        assert c.get("/bookings", params=period, headers=user).json() == []
