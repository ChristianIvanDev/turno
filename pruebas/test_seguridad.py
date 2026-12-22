import pytest
from fastapi.testclient import TestClient

from turno.api import crear
from turno.config import Config, leer
from turno.limite import Limite
from turno.migrar import migrar

from .conftest import ADMIN, CLAVE


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("post", "/admin/servicios"),
        ("post", "/admin/recursos"),
        ("post", "/admin/bloqueos"),
        ("get", "/admin/agenda"),
        ("delete", "/admin/bloqueos/00000000-0000-0000-0000-000000000000"),
    ],
)
@pytest.mark.parametrize("cabeceras", [{}, {"X-Clave-Admin": "otra"}])
def test_administracion_pide_clave(api, metodo, ruta, cabeceras):
    r = api.request(metodo, ruta, headers=cabeceras)
    assert (r.status_code, r.json()["codigo"]) == (401, "sin_permiso")


def test_los_datos_raros_son_422_y_no_se_repiten(consultorio, api):
    for mas in ({"cliente": "   "}, {"cliente": "x" * 81}, {"cliente": "nulo\x00aquí"}, {"estado": "cancelada"}, {"recurso_id": 10**12}):
        r = consultorio.cita(**mas)
        assert (r.status_code, r.json()["codigo"]) == (422, "dato_no_valido"), mas
        assert "xxxx" not in r.text
    texto = "Robert'); DROP TABLE ocupaciones;--"
    assert consultorio.cita(cliente=texto).json()["cliente"] == texto


def test_las_rutas_que_no_existen_usan_el_mismo_formato(api):
    assert api.get("/nada").json() == {"codigo": "no_existe", "mensaje": "Not Found"}


def test_cabeceras_y_cors(api):
    r = api.get("/salud", headers={"Origin": "https://ejemplo.test"})
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["access-control-allow-origin"] == "https://ejemplo.test"
    assert "access-control-allow-origin" not in api.get("/salud", headers={"Origin": "https://otro.test"}).headers


def test_limite_de_peticiones(url):
    with TestClient(crear(Config(url, CLAVE, (), 3))) as c:
        ruta = "/citas/00000000-0000-0000-0000-000000000000"
        assert [c.get(ruta).status_code for _ in range(4)] == [404, 404, 404, 429]
        # Adivinar la clave de administración también gasta del mismo tope.
        assert c.get("/admin/agenda", headers=ADMIN).status_code == 429


def test_la_cubeta_se_rellena_y_no_crece_sin_fin():
    lim = Limite(60, max_ips=2)
    assert all(lim.permite("a", 0) for _ in range(60)) and not lim.permite("a", 0)
    assert lim.permite("a", 1)
    for ip in "bcd":
        lim.permite(ip, 1)
    assert len(lim.cubetas) == 2


def test_sin_base_responde_503_sin_detalles(url):
    app = crear(Config(url, CLAVE, (), 100))
    with TestClient(app) as c:
        app.state.pool.close()
        r = c.get("/servicios")
    assert r.status_code == 503
    assert "postgres" not in r.text.lower()


def test_configuracion_incompleta_no_arranca(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("CLAVE_ADMIN", "corta")
    with pytest.raises(RuntimeError, match="CLAVE_ADMIN"):
        leer()
    monkeypatch.setenv("CLAVE_ADMIN", CLAVE)
    monkeypatch.setenv("ORIGENES", "*")
    with pytest.raises(RuntimeError, match="ORIGENES"):
        leer()


def test_migrar_dos_veces_no_repite(url):
    assert migrar(url) == []
