"""La transacción se confirma ANTES de enviar la respuesta HTTP.

Regresión (prod, dic-2026): `sesion()` hace `commit()` después del `yield` y FastAPI,
por defecto, corre esa salida DESPUÉS de enviar la respuesta. El navegador recibía
el 200 del login con la cookie, pedía `/api/unidades` en el mismo instante y la fila
de `sesion` aún no existía → 401 → de vuelta al login. Igual con los guardados: el
201 llegaba antes del commit (y si el commit fallaba, el usuario ya había visto «ok»).

Los demás tests no lo ven: `conftest` comparte una sola sesión y `TestClient` espera
el ciclo ASGI completo. Aquí se llama la app ASGI a mano y, en el instante en que
sale `http.response.start`, se mira la BD desde OTRA conexión.
"""

import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from nomina.dominio.entidades.usuario import Rol
from nomina.infraestructura.api.app import crear_app
from nomina.infraestructura.persistencia import base
from nomina.infraestructura.persistencia.base import Base, crear_engine, fabrica_sesiones
from nomina.infraestructura.persistencia.modelos import SesionModel
from nomina.infraestructura.seguridad.auth import crear_usuario

EMAIL = "carrera@prueba.co"
CONTRASENA = "clave-de-prueba-123"


@pytest.fixture
def url_bd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """BD SQLite en ARCHIVO (dos conexiones reales) que usa la dependencia `sesion`."""
    url = f"sqlite:///{tmp_path / 'carrera.sqlite3'}"
    engine = crear_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        crear_usuario(s, EMAIL, CONTRASENA, Rol.ADMIN)
        s.commit()
    monkeypatch.setattr(base, "_engine", engine)
    monkeypatch.setattr(base, "_sessionmaker", fabrica_sesiones(engine))
    return url


def _sesiones_confirmadas(url: str) -> int:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return conn.scalar(select(func.count()).select_from(SesionModel)) or 0
    finally:
        engine.dispose()


def test_login_confirma_la_sesion_antes_de_responder(url_bd: str) -> None:
    app = crear_app()
    cuerpo = json.dumps({"email": EMAIL, "contrasena": CONTRASENA}).encode()
    visto: dict[str, int] = {}
    enviado = False

    async def receive() -> dict:
        nonlocal enviado
        if not enviado:
            enviado = True
            return {"type": "http.request", "body": cuerpo, "more_body": False}
        await asyncio.sleep(3600)  # nunca: el cliente no se desconecta
        return {"type": "http.disconnect"}

    async def send(mensaje: dict) -> None:
        if mensaje["type"] == "http.response.start":
            visto["status"] = mensaje["status"]
            # Lo que vería la siguiente petición del navegador en este instante.
            visto["sesiones"] = _sesiones_confirmadas(url_bd)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/auth/login",
        "raw_path": b"/api/auth/login",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"host", b"testserver")],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))

    assert visto["status"] == 200
    assert visto["sesiones"] == 1, "la sesión se confirmó DESPUÉS de enviar la respuesta"
