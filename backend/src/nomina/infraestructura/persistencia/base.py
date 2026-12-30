from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from nomina.infraestructura.config import settings


class Base(DeclarativeBase):
    pass


def crear_engine(url: str | None = None) -> Engine:
    url = url or settings().database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args)


def fabrica_sesiones(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


_engine: Engine | None = None
_sessionmaker: sessionmaker[Session] | None = None


def sesion() -> Iterator[Session]:
    """Dependencia de FastAPI: una sesión por request, commit al éxito.

    Declárela SIEMPRE con `Depends(sesion, scope="function")`: con el scope por
    defecto ("request") FastAPI corre el `commit()` DESPUÉS de enviar la respuesta, y
    el navegador alcanza a pedir lo siguiente antes de que exista lo guardado (login
    → 401 en producción, dic-2026). Ver `tests/test_commit_antes_de_responder.py`.
    """
    global _engine, _sessionmaker
    if _sessionmaker is None:
        _engine = crear_engine()
        _sessionmaker = fabrica_sesiones(_engine)
    with _sessionmaker() as session:
        yield session
        session.commit()
