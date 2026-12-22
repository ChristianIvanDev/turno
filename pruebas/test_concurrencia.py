"""Muchas personas a la vez contra un PostgreSQL de verdad."""

import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from uuid import uuid4

import psycopg

EMPALMES = """
SELECT count(*) FROM ocupaciones a JOIN ocupaciones b
  ON a.recurso_id = b.recurso_id AND a.id < b.id AND a.apartado && b.apartado
WHERE a.estado = 'activa' AND b.estado = 'activa'
"""


def a_la_vez(n, tarea):
    """Corre `tarea(i)` en n hilos que arrancan juntos."""
    salida = Barrier(n)

    def correr(i):
        salida.wait()
        return tarea(i)

    with ThreadPoolExecutor(n) as hilos:
        return list(hilos.map(correr, range(n)))


def test_cincuenta_por_la_misma_hora_gana_una(consultorio, con):
    estados = Counter(r.status_code for r in a_la_vez(50, lambda _: consultorio.cita("10:00")))
    assert estados == {201: 1, 409: 49}
    assert con.execute("SELECT count(*) FROM ocupaciones WHERE recurso_id = %s", (consultorio.id,)).fetchone() == (1,)


def test_reintentos_simultaneos_con_la_misma_clave(consultorio):
    clave = uuid4().hex
    rs = a_la_vez(20, lambda _: consultorio.cita("10:00", clave=clave))
    assert {r.status_code for r in rs} == {201}
    assert len({r.json()["id"] for r in rs}) == 1


def test_misma_clave_en_dos_recursos_a_la_vez(consultorio):
    otro, clave = consultorio.recurso(), uuid4().hex
    rs = a_la_vez(10, lambda i: consultorio.cita("10:00", clave=clave, recurso_id=[consultorio.id, otro][i % 2]))
    assert Counter(r.status_code for r in rs) == {201: 5, 409: 5}


def test_intercambios_cruzados_no_se_traban(consultorio, api):
    """Dos citas que intentan tomar cada una el lugar de la otra: ninguna puede, y ninguna se pierde."""
    a, b = consultorio.cita("10:00").json(), consultorio.cita("11:00").json()
    pares = [(a, b), (b, a)] * 10
    rs = a_la_vez(20, lambda i: api.patch(f"/citas/{pares[i][0]['id']}", json={"inicio": pares[i][1]["inicio"]}))
    assert {r.status_code for r in rs} == {409}


def test_mezcla_al_azar_sin_empalmes(consultorio, api, con):
    """Apartar, mover y cancelar al azar en dos recursos: nunca queda un cruce ni un error 500."""
    recursos = [consultorio.id, consultorio.recurso()]
    base = datetime.fromisoformat(consultorio.cita("09:00").json()["inicio"])

    def persona(i):
        azar, mias, estados = random.Random(i), [], []
        for _ in range(12):
            inicio = (base + timedelta(minutes=15 * azar.randrange(20))).isoformat()
            accion = azar.random()
            if accion < 0.6 or not mias:
                r = consultorio.cita(recurso_id=azar.choice(recursos), servicio_id=azar.choice([consultorio.consulta, consultorio.limpieza]), inicio=inicio)
                if r.status_code == 201:
                    mias.append(r.json()["id"])
            elif accion < 0.8:
                r = api.patch(f"/citas/{azar.choice(mias)}", json={"inicio": inicio})
            else:
                r = api.post(f"/citas/{mias.pop()}/cancelar")
            estados.append(r.status_code)
        return estados

    estados = Counter(e for lista in a_la_vez(20, persona) for e in lista)
    assert set(estados) <= {200, 201, 409, 422}, estados
    assert estados[201] > 10 and estados[409] > 10
    assert con.execute(EMPALMES).fetchone() == (0,)


def test_la_restriccion_protege_aunque_se_salten_las_reglas(consultorio, url, con):
    """Un INSERT directo, sin pasar por la API ni por las funciones, tampoco puede encimar."""
    inicio = datetime.fromisoformat(consultorio.cita("09:00").json()["inicio"]) + timedelta(hours=1)

    def directo(i):
        with psycopg.connect(url) as c:
            try:
                c.execute(
                    """INSERT INTO ocupaciones (tipo, recurso_id, servicio_id, inicio, fin, apartado, cliente, contacto)
                       VALUES ('cita', %s, %s, %s, %s, tstzrange(%s, %s), 'Directo', 'sin api')""",
                    (consultorio.id, consultorio.consulta, *[inicio, inicio + timedelta(minutes=30)] * 2),
                )
                c.commit()
                return "entra"
            except (psycopg.errors.ExclusionViolation, psycopg.errors.DeadlockDetected):
                return "rechazada"

    assert Counter(a_la_vez(10, directo))["entra"] == 1
    assert con.execute(EMPALMES).fetchone() == (0,)
