import os
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

engine = create_engine(os.getenv("DATABASE_URL", "sqlite:///./booking.db"),
                       connect_args={"check_same_thread": False, "timeout": 15})


# SQLite: BEGIN IMMEDIATE блокирует запись на всю транзакцию, поэтому два
# параллельных запроса не могут оба пройти проверку пересечения.
@event.listens_for(engine, "connect")
def _connect(conn, _):
    conn.isolation_level = None
    conn.execute("PRAGMA foreign_keys=ON")


@event.listens_for(engine, "begin")
def _begin(conn):
    conn.exec_driver_sql("BEGIN IMMEDIATE")


SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    with SessionLocal() as db:
        yield db
