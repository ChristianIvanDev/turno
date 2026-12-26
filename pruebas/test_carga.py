"""Qué pasa cuando llega más gente de la que cabe."""

import asyncio

import pytest

from turno.api import Cupo


def peticion(ruta):
    return {"type": "http", "path": ruta, "method": "GET", "headers": []}


async def escenario(cupo, llegadas, soltar):
    """Manda las peticiones una tras otra sin que ninguna termine, y devuelve el estado de cada una."""
    estados = {}

    async def una(i, ruta):
        async def send(mensaje):
            if mensaje["type"] == "http.response.start":
                estados[i] = mensaje["status"]

        await cupo(peticion(ruta), None, send)

    tareas = []
    for i, ruta in enumerate(llegadas):
        tareas.append(asyncio.create_task(una(i, ruta)))
        await asyncio.sleep(0)
    rechazadas = dict(estados)
    soltar.set()
    await asyncio.gather(*tareas)
    return rechazadas, estados


def cupo_lento(maximo):
    soltar = asyncio.Event()

    async def app(scope, receive, send):
        await soltar.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    return Cupo(app, maximo), soltar


def test_se_rechaza_primero_a_quien_llega_y_al_final_a_quien_aparta():
    async def correr():
        cupo, soltar = cupo_lento(2)
        horas = "/recursos/1/disponibilidad"
        llegadas = ["/recursos"] * 3 + [horas] * 3 + ["/citas"] * 3 + ["/salud"]
        rechazadas, estados = await escenario(cupo, llegadas, soltar)
        assert rechazadas == {2: 503, 5: 503, 8: 503}  # el tercero de cada escalón, y sin esperar a nadie
        assert [estados[i] for i in (0, 1, 3, 4, 6, 7, 9)] == [200] * 7
        assert cupo.en_curso == 0

    asyncio.run(correr())


def test_un_error_tambien_devuelve_el_lugar():
    async def falla(scope, receive, send):
        raise ValueError

    cupo = Cupo(falla, 1)
    for _ in range(3):
        with pytest.raises(ValueError):
            asyncio.run(cupo(peticion("/recursos"), None, None))
    assert cupo.en_curso == 0


def test_el_rechazo_dice_cuando_volver_y_lleva_las_cabeceras(url):
    from fastapi.testclient import TestClient

    from turno.api import crear
    from turno.config import Config

    with TestClient(crear(Config(url, "x" * 24, (), 1000, en_curso_max=0))) as api:
        r = api.get("/recursos")
        assert (r.status_code, r.json()["codigo"], r.headers["Retry-After"]) == (503, "sin_servicio", "5")
        assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["Cache-Control"] == "no-store"
        assert api.get("/salud").status_code == 200


def test_un_recurso_se_crea_completo_o_no_se_crea(api, consultorio, con):
    """Con autocommit, dar de alta un recurso con horarios encimados no debe dejar el recurso a medias."""
    from .conftest import ADMIN

    antes = con.execute("SELECT count(*) FROM recursos").fetchone()
    horarios = [{"dia": 1, "abre": "09:00", "cierra": "12:00"}, {"dia": 1, "abre": "11:00", "cierra": "13:00"}]
    r = api.post("/admin/recursos", headers=ADMIN, json={"nombre": "A medias", "servicios": [consultorio.consulta], "horarios": horarios})
    assert r.status_code == 422, r.text
    assert con.execute("SELECT count(*) FROM recursos").fetchone() == antes
