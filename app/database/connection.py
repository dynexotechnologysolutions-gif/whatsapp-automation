from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Optional

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import ensure_storage_directories, load_settings, resolve_path


def _normalize_database_url(database_url: Optional[str] = None) -> str:
	return database_url or load_settings().database_url


def _resolve_sqlite_database_path(database_url: str) -> Path | None:
	url = make_url(database_url)
	if url.get_backend_name() != "sqlite":
		return None

	database = url.database
	if not database or database == ":memory:":
		return None

	return resolve_path(database, base_dir=Path.cwd())


# SQLite concurrency / durability configuration (Phase 11.6).
#
# WAL journal mode lets readers and writers proceed concurrently against the same
# database file (one writer at a time, but readers are never blocked by a writer
# and vice-versa) — exactly the access pattern this app uses across the Streamlit
# UI thread, campaign worker threads and the WhatsApp service. The mode is a
# persistent database-level setting: setting it here on every connect is
# idempotent and guarantees every connection (including ones opened by tests or
# ad-hoc tooling) observes WAL rather than SQLite's default ``delete`` mode.
#
# ``busy_timeout`` makes a writer block-and-retry (instead of immediately
# raising ``database is locked``) when another writer holds the lock, which is
# the correct behavior under the app's multi-writer threads. ``synchronous=NORMAL``
# keeps WAL safe across process crashes while avoiding the per-commit fsync that
# ``FULL`` would impose. ``foreign_keys=ON`` enforcement is per-connection and
# must be set on every connection (SQLite does not persist it).
_SQLITE_WAL_MODE = "WAL"
_SQLITE_BUSY_TIMEOUT_MS = 5000
_SQLITE_SYNCHRONOUS = "NORMAL"


def _configure_sqlite_engine(engine: Engine) -> None:
	@event.listens_for(engine, "connect")
	def _set_sqlite_pragma(dbapi_connection, connection_record) -> None:  # type: ignore[no-untyped-def]
		cursor = dbapi_connection.cursor()
		try:
			cursor.execute(f"PRAGMA journal_mode={_SQLITE_WAL_MODE}")
		except Exception:  # pragma: no cover - defensive: never break connect on a pragma
			pass
		cursor.execute(f"PRAGMA synchronous={_SQLITE_SYNCHRONOUS}")
		cursor.execute(f"PRAGMA busy_timeout={_SQLITE_BUSY_TIMEOUT_MS}")
		cursor.execute("PRAGMA foreign_keys=ON")
		cursor.close()


@lru_cache(maxsize=8)
def _engine_cache(database_url: str) -> Engine:
	sqlite_path = _resolve_sqlite_database_path(database_url)
	if sqlite_path is not None:
		sqlite_path.parent.mkdir(parents=True, exist_ok=True)

	engine = create_engine(
		database_url,
		connect_args={"check_same_thread": False} if database_url.startswith("sqlite") else {},
		future=True,
	)

	if database_url.startswith("sqlite"):
		_configure_sqlite_engine(engine)

	return engine


def get_engine(database_url: Optional[str] = None) -> Engine:
	return _engine_cache(_normalize_database_url(database_url))


@lru_cache(maxsize=8)
def _session_factory_cache(database_url: str) -> sessionmaker[Session]:
	return sessionmaker(
		bind=get_engine(database_url),
		autoflush=False,
		autocommit=False,
		expire_on_commit=False,
		class_=Session,
	)


def get_session_factory(database_url: Optional[str] = None) -> sessionmaker[Session]:
	return _session_factory_cache(_normalize_database_url(database_url))


@contextmanager
def session_scope(database_url: Optional[str] = None) -> Iterator[Session]:
	session = get_session_factory(database_url)()
	try:
		yield session
		session.commit()
	except Exception:
		session.rollback()
		raise
	finally:
		session.close()


def initialize_database(database_url: Optional[str] = None) -> None:
	settings = load_settings()
	ensure_storage_directories(settings)

	from app.database.schema import initialize_schema

	initialize_schema(get_engine(database_url or settings.database_url))
