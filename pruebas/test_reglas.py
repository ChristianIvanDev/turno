from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from .conftest import ADMIN, CDMX, proximo


def codigo(r):
    return r.status_code, r.json()["codigo"]


def test_disponibilidad_respeta_los_dos_turnos(consultorio):
    libres = consultorio.libres()
    assert libres[0] == "09:00"
    assert "13:30" in libres and "13:45" not in libres  # la de 30 minutos cabe justo antes de las 14:00
    assert "15:00" not in libres
    assert libres[-1] == "18:30"
    assert consultorio.libres(dia=proximo(7)) == []  # domingo


def test_apartar_quita_las_horas_que_se_cruzan(consultorio):
    r = consultorio.cita("10:00")
    assert r.status_code == 201
    assert "contacto" not in r.json()
    libres = consultorio.libres()
    assert not {"09:45", "10:00", "10:15"} & set(libres)
    assert {"09:30", "10:30"} <= set(libres)  # las que solo se tocan sí caben


def test_el_margen_ocupa_pero_no_alarga_la_cita(consultorio):
    r = consultorio.cita("10:00", servicio_id=consultorio.limpieza).json()
    dura = datetime.fromisoformat(r["fin"]) - datetime.fromisoformat(r["inicio"])
    assert dura == timedelta(minutes=45)
    libres = consultorio.libres()
    assert "10:45" not in libres and "11:00" in libres


@pytest.mark.parametrize(
    ("hora", "esperado"),
    [("08:00", "fuera_de_horario"), ("13:45", "fuera_de_horario"), ("15:00", "fuera_de_horario"), ("10:07", "fuera_de_horario")],
)
def test_fuera_de_horario(consultorio, hora, esperado):
    assert codigo(consultorio.cita(hora)) == (422, esperado)


def test_fechas_no_validas(consultorio):
    assert codigo(consultorio.cita(dia=proximo(1, date.today() - timedelta(days=30)))) == (422, "fecha_no_valida")
    assert codigo(consultorio.cita(dia=proximo(1, date.today() + timedelta(days=200)))) == (422, "fecha_no_valida")
    sin_zona = f"{consultorio.lunes}T10:00:00"
    assert codigo(consultorio.cita(inicio=sin_zona)) == (422, "dato_no_valido")


def test_servicio_y_recurso_que_no_existen(consultorio, api):
    otro = api.post("/admin/servicios", headers=ADMIN, json={"nombre": f"Otro {uuid4().hex[:8]}", "duracion_min": 30}).json()["id"]
    assert codigo(consultorio.cita(servicio_id=otro)) == (422, "servicio_no_disponible")
    assert codigo(consultorio.cita(servicio_id=999_999)) == (404, "no_existe")
    assert codigo(consultorio.cita(recurso_id=999_999)) == (404, "no_existe")


def test_reintentar_con_la_misma_clave_no_duplica(consultorio):
    clave = uuid4().hex
    una, dos = consultorio.cita("11:00", clave=clave), consultorio.cita("11:00", clave=clave)
    assert una.status_code == dos.status_code == 201
    assert una.json()["id"] == dos.json()["id"]
    assert codigo(consultorio.cita("12:00", clave=clave)) == (409, "clave_repetida")


def test_mover(consultorio, api):
    a, b = consultorio.cita("10:00").json(), consultorio.cita("12:00").json()
    ocupada = api.patch(f"/citas/{a['id']}", json={"inicio": b["inicio"]})
    assert codigo(ocupada) == (409, "horario_ocupado")
    assert api.get(f"/citas/{a['id']}").json()["inicio"] == a["inicio"]  # se quedó como estaba

    # Moverla 15 minutos la cruza consigo misma, y eso está bien.
    nuevo = (datetime.fromisoformat(a["inicio"]) + timedelta(minutes=15)).isoformat()
    assert api.patch(f"/citas/{a['id']}", json={"inicio": nuevo}).status_code == 200
    libres = consultorio.libres()
    assert "09:45" in libres and "10:30" not in libres and "10:45" in libres


def test_cancelar_libera_y_se_puede_repetir(consultorio, api):
    c = consultorio.cita("10:00").json()
    for _ in range(2):
        r = api.post(f"/citas/{c['id']}/cancelar")
        assert (r.status_code, r.json()["estado"]) == (200, "cancelada")
    assert "10:00" in consultorio.libres()
    assert codigo(api.patch(f"/citas/{c['id']}", json={"inicio": c["inicio"]})) == (422, "fecha_no_valida")
    assert codigo(api.post(f"/citas/{uuid4()}/cancelar")) == (404, "no_existe")


def test_bloqueos(consultorio, api):
    def bloquear(de, a):
        dia = consultorio.lunes
        return api.post(
            "/admin/bloqueos",
            headers=ADMIN,
            json={
                "recurso_id": consultorio.id,
                "inicio": datetime(dia.year, dia.month, dia.day, de, tzinfo=CDMX).isoformat(),
                "fin": datetime(dia.year, dia.month, dia.day, a, tzinfo=CDMX).isoformat(),
                "motivo": "Capacitación",
            },
        )

    b = bloquear(9, 11)
    assert b.status_code == 201
    assert consultorio.libres()[0] == "11:00"
    assert codigo(consultorio.cita("10:00")) == (409, "horario_ocupado")
    consultorio.cita("12:00")
    assert codigo(bloquear(11, 13)) == (409, "horario_ocupado")  # no pisa la cita
    assert codigo(bloquear(13, 11)) == (422, "dato_no_valido")
    # Un bloqueo no es una cita: por la vía pública no se ve ni se cancela.
    assert codigo(api.get(f"/citas/{b.json()['id']}")) == (404, "no_existe")
    assert codigo(api.post(f"/citas/{b.json()['id']}/cancelar")) == (404, "no_existe")
    assert api.delete(f"/admin/bloqueos/{b.json()['id']}", headers=ADMIN).status_code == 204
    assert consultorio.libres()[0] == "09:00"


def test_agenda_muestra_el_dia_local(consultorio, api):
    consultorio.cita("18:30")  # en UTC ya es el día siguiente
    dia = consultorio.lunes.isoformat()
    r = api.get("/admin/agenda", headers=ADMIN, params={"recurso_id": consultorio.id, "desde": dia, "hasta": dia}).json()
    assert [x["contacto"] for x in r] == ["ana@ejemplo.test"]
    martes = (consultorio.lunes + timedelta(days=1)).isoformat()
    assert api.get("/admin/agenda", headers=ADMIN, params={"recurso_id": consultorio.id, "desde": martes, "hasta": martes}).json() == []


def test_cambio_de_horario_en_la_frontera(consultorio, con):
    """Tijuana sí cambia la hora: el 14 de marzo de 2027 el reloj salta de las 2:00 a las 3:00."""
    tijuana = ZoneInfo("America/Tijuana")
    r = consultorio.recurso(zona="America/Tijuana", dias=[7], turnos=[("00:30", "05:00")])

    def horas(fecha, ahora):
        filas = con.execute("SELECT inicio, fin FROM disponibilidad(%s, %s, %s, %s)", (r, consultorio.consulta, fecha, ahora)).fetchall()
        assert all(fin - inicio == timedelta(minutes=30) for inicio, fin in filas)
        return [i.astimezone(tijuana).strftime("%H:%M") for i, _ in filas]

    salto = horas(date(2027, 3, 14), datetime(2027, 3, 1, tzinfo=tijuana))
    assert "01:45" in salto and "03:00" in salto
    assert not [h for h in salto if h.startswith("02")]  # esa hora no existió
    normal = horas(date(2027, 3, 21), datetime(2027, 3, 1, tzinfo=tijuana))
    assert "02:00" in normal and len(normal) == len(salto) + 4
