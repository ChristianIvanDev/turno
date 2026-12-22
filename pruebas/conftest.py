import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from turno.api import crear
from turno.config import Config
from turno.migrar import migrar

SERVIDOR = os.environ.get("PRUEBAS_URL", "postgresql://postgres:postgres@localhost:5432/postgres")
CLAVE = "clave-solo-para-las-pruebas-123"
ADMIN = {"X-Clave-Admin": CLAVE}
CDMX = ZoneInfo("America/Mexico_City")


@pytest.fixture(scope="session")
def url():
    """Una base nueva para las pruebas, que se borra al terminar."""
    nombre = f"turno_pruebas_{uuid4().hex[:8]}"
    with psycopg.connect(SERVIDOR, autocommit=True) as con:
        con.execute(f"CREATE DATABASE {nombre}")
    base = make_conninfo(SERVIDOR, dbname=nombre)
    migrar(base)
    yield base
    with psycopg.connect(SERVIDOR, autocommit=True) as con:
        con.execute(f"DROP DATABASE {nombre} WITH (FORCE)")


@pytest.fixture(scope="session")
def api(url):
    with TestClient(crear(Config(url, CLAVE, ("https://ejemplo.test",), 1_000_000))) as c:
        yield c


@pytest.fixture
def con(url):
    with psycopg.connect(url, autocommit=True) as c:
        yield c


def proximo(dia_iso: int, desde: date | None = None) -> date:
    """El siguiente día de la semana, al menos una semana adelante."""
    d = (desde or date.today()) + timedelta(days=7)
    return d + timedelta(days=(dia_iso - d.isoweekday()) % 7)


@pytest.fixture
def consultorio(api):
    """Un recurso y dos servicios propios de cada prueba: lunes a viernes de 9 a 14 y de 16 a 19."""
    s = uuid4().hex[:8]

    def servicio(nombre, duracion, margen=0):
        return api.post("/admin/servicios", headers=ADMIN, json={"nombre": f"{nombre} {s}", "duracion_min": duracion, "margen_min": margen}).json()["id"]

    consulta, limpieza = servicio("Consulta", 30), servicio("Limpieza", 45, 15)

    def recurso(nombre="Dra. Salas", zona="America/Mexico_City", dias=range(1, 6), turnos=(("09:00", "14:00"), ("16:00", "19:00"))):
        r = api.post(
            "/admin/recursos",
            headers=ADMIN,
            json={
                "nombre": f"{nombre} {uuid4().hex[:8]}",
                "zona": zona,
                "servicios": [consulta, limpieza],
                "horarios": [{"dia": d, "abre": a, "cierra": c} for d in dias for a, c in turnos],
            },
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    lunes = proximo(1)
    propio = recurso()

    def cita(hora="10:00", recurso_id=propio, servicio_id=consulta, dia=lunes, zona=CDMX, clave=None, **mas):
        h, mi = map(int, hora.split(":"))
        cuerpo = {
            "recurso_id": recurso_id,
            "servicio_id": servicio_id,
            "inicio": datetime(dia.year, dia.month, dia.day, h, mi, tzinfo=zona).isoformat(),
            "cliente": "Ana Prueba",
            "contacto": "ana@ejemplo.test",
            **mas,
        }
        return api.post("/citas", json=cuerpo, headers={"Idempotency-Key": clave} if clave else {})

    def libres(servicio_id=consulta, dia=lunes, recurso_id=propio, zona=CDMX):
        r = api.get(f"/recursos/{recurso_id}/disponibilidad", params={"servicio_id": servicio_id, "fecha": dia.isoformat()})
        assert r.status_code == 200, r.text
        return [datetime.fromisoformat(x["inicio"]).astimezone(zona).strftime("%H:%M") for x in r.json()["huecos"]]

    return SimpleNamespace(id=propio, consulta=consulta, limpieza=limpieza, lunes=lunes, recurso=recurso, cita=cita, libres=libres)
