import os
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from link_engine.config import get_config
from link_engine.db.models import Base

_engine_cache: dict = {}
_session_factory_cache: dict = {}


def _default_db_path() -> str:
    cfg = get_config()
    return cfg.get("db_path", os.environ.get("LINK_ENGINE_DB", "data/link_engine.db"))


def get_engine(db_path: str = None):
    if db_path is None:
        db_path = _default_db_path()
    if db_path not in _engine_cache:
        engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(engine, "connect")
        def set_sqlite_pragma(dbapi_conn, connection_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(engine)
        _engine_cache[db_path] = engine
    return _engine_cache[db_path]


def get_session_factory(db_path: str = None):
    if db_path is None:
        db_path = _default_db_path()
    if db_path not in _session_factory_cache:
        _session_factory_cache[db_path] = sessionmaker(
            autocommit=False, autoflush=False, bind=get_engine(db_path)
        )
    return _session_factory_cache[db_path]


@contextmanager
def get_session(db_path: str = None):
    factory = get_session_factory(db_path)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()