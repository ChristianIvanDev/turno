import logging
import secrets
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout
from starlette.exceptions import HTTPException as ErrorHttp

from . import modelos as m
from .config import Config, leer
from .limite import Limite

log = logging.getLogger("turno")

# SQLSTATE de db/migraciones/002_reglas.sql → respuesta HTTP
REGLAS = {
    "TU001": (404, "no_existe"),
    "TU002": (422, "servicio_no_disponible"),
    "TU003": (422, "fuera_de_horario"),
    "TU004": (409, "horario_ocupado"),
    "TU005": (422, "fecha_no_valida"),
    "TU006": (409, "clave_repetida"),
}


def error(estado: int, codigo: str, mensaje: str, **cabeceras: str) -> JSONResponse:
    return JSONResponse({"codigo": codigo, "mensaje": mensaje}, estado, cabeceras or None)


async def base(peticion: Request) -> ConnectionPool:
    return peticion.app.state.pool


# Cada ruta abre su transacción con `with db.connection()`, y no con una dependencia que la entregue abierta.
# Así pedir la conexión, consultar y confirmar pasan en un solo hilo. Repartido en varios, con muchas
# peticiones juntas todos los hilos esperan conexión y quien ya la tiene se queda sin hilo para seguir.
# De paso, un 201 significa que la cita ya quedó guardada.
Base = Annotated[ConnectionPool, Depends(base)]


async def solo_admin(peticion: Request, x_clave_admin: Annotated[str, Header()] = "") -> None:
    esperada = peticion.app.state.config.clave_admin
    if not secrets.compare_digest(x_clave_admin.encode(), esperada.encode()):
        raise HTTPException(401, "Falta la clave de administración o no es correcta.")


async def con_limite(peticion: Request) -> None:
    ip = peticion.client.host if peticion.client else "?"
    if not peticion.app.state.limite.permite(ip):
        raise HTTPException(429, "Demasiadas peticiones. Intenta en un minuto.", {"Retry-After": "60"})


ERRORES = {c: {"model": m.Error} for c in (404, 409, 422, 429)}
publica = APIRouter(tags=["Reservar"], responses=ERRORES)
admin = APIRouter(
    prefix="/admin",
    tags=["Administración"],
    dependencies=[Depends(con_limite), Depends(solo_admin)],
    responses={**ERRORES, 401: {"model": m.Error}},
)


@publica.get("/salud", tags=["Operación"])
def salud(db: Base) -> dict[str, str]:
    with db.connection() as con:
        con.execute("SELECT 1")
        return {"estado": "bien"}


@publica.get("/servicios")
def servicios(db: Base) -> list[m.Servicio]:
    with db.connection() as con:
        return con.execute("SELECT id, nombre, duracion_min, margen_min FROM servicios ORDER BY id").fetchall()


@publica.get("/recursos")
def recursos(db: Base) -> list[m.Recurso]:
    with db.connection() as con:
        return con.execute(
            """SELECT r.id, r.nombre, r.zona,
                      coalesce(array_agg(rs.servicio_id ORDER BY rs.servicio_id) FILTER (WHERE rs.servicio_id IS NOT NULL), '{}') AS servicios
               FROM recursos r LEFT JOIN recurso_servicio rs ON rs.recurso_id = r.id
               GROUP BY r.id ORDER BY r.id"""
        ).fetchall()


@publica.get("/recursos/{recurso_id}/disponibilidad")
def disponibilidad(recurso_id: m.Id, servicio_id: Annotated[m.Id, Query()], fecha: date, db: Base) -> m.Disponibilidad:
    """Horas libres para un servicio en un día, ya sin lo ocupado."""
    with db.connection() as con:
        fila = con.execute("SELECT zona FROM recursos WHERE id = %s", (recurso_id,)).fetchone()
        if not fila:
            raise HTTPException(404, "No existe ese recurso.")
        huecos = con.execute("SELECT inicio, fin FROM disponibilidad(%s, %s, %s)", (recurso_id, servicio_id, fecha)).fetchall()
        return m.Disponibilidad(recurso_id=recurso_id, servicio_id=servicio_id, fecha=fecha, zona=fila["zona"], huecos=huecos)


CITA = "id, recurso_id, servicio_id, inicio, fin, cliente, estado"
OCUPACION = "id, tipo, recurso_id, servicio_id, inicio, fin, cliente, contacto, motivo, estado"


@publica.post("/citas", status_code=201, dependencies=[Depends(con_limite)])
def apartar(
    cita: m.CitaNueva,
    db: Base,
    idempotency_key: Annotated[str | None, Header(min_length=8, max_length=100, pattern=r"^[\x21-\x7e]+$")] = None,
) -> m.Cita:
    """Aparta una hora. Con `Idempotency-Key`, repetir la petición devuelve la misma cita."""
    with db.connection() as con:
        return con.execute(
            f"SELECT {CITA} FROM apartar(%s, %s, %s, %s, %s, %s)",
            (cita.recurso_id, cita.servicio_id, cita.inicio, cita.cliente, cita.contacto, idempotency_key),
        ).fetchone()


# El identificador es un UUID al azar (122 bits): quien lo tiene es quien hizo la cita.
@publica.get("/citas/{cita_id}", dependencies=[Depends(con_limite)])
def ver_cita(cita_id: UUID, db: Base) -> m.Cita:
    with db.connection() as con:
        fila = con.execute(f"SELECT {CITA} FROM ocupaciones WHERE id = %s AND tipo = 'cita'", (cita_id,)).fetchone()
        if not fila:
            raise HTTPException(404, "No existe esa cita.")
        return fila


@publica.patch("/citas/{cita_id}", dependencies=[Depends(con_limite)])
def mover(cita_id: UUID, cambio: m.Mover, db: Base) -> m.Cita:
    """Cambia la hora. Si la nueva ya está ocupada, la cita se queda como estaba."""
    with db.connection() as con:
        return con.execute(f"SELECT {CITA} FROM mover(%s, %s)", (cita_id, cambio.inicio)).fetchone()


@publica.post("/citas/{cita_id}/cancelar", dependencies=[Depends(con_limite)])
def cancelar(cita_id: UUID, db: Base) -> m.Cita:
    with db.connection() as con:
        return con.execute(f"SELECT {CITA} FROM cancelar(%s)", (cita_id,)).fetchone()


@admin.post("/servicios", status_code=201)
def crear_servicio(s: m.ServicioNuevo, db: Base) -> m.Servicio:
    with db.connection() as con:
        return con.execute(
            "INSERT INTO servicios (nombre, duracion_min, margen_min) VALUES (%s, %s, %s) RETURNING id, nombre, duracion_min, margen_min",
            (s.nombre, s.duracion_min, s.margen_min),
        ).fetchone()


@admin.post("/recursos", status_code=201)
def crear_recurso(r: m.RecursoNuevo, db: Base) -> m.Recurso:
    servicios = sorted(set(r.servicios))
    with db.connection() as con:
        fila = con.execute("INSERT INTO recursos (nombre, zona) VALUES (%s, %s) RETURNING id", (r.nombre, r.zona)).fetchone()
        with con.cursor() as cur:
            cur.executemany("INSERT INTO recurso_servicio VALUES (%s, %s)", [(fila["id"], s) for s in servicios])
            cur.executemany(
                "INSERT INTO horarios (recurso_id, dia, abre, cierra) VALUES (%s, %s, %s, %s)",
                [(fila["id"], h.dia, h.abre, h.cierra) for h in r.horarios],
            )
        return m.Recurso(id=fila["id"], nombre=r.nombre, zona=r.zona, servicios=servicios)


@admin.post("/bloqueos", status_code=201)
def bloquear(b: m.BloqueoNuevo, db: Base) -> m.Ocupacion:
    """Cierra un periodo. Si ya hay citas dentro, se rechaza en vez de cancelarlas."""
    with db.connection() as con:
        return con.execute(f"SELECT {OCUPACION} FROM bloquear(%s, %s, %s, %s)", (b.recurso_id, b.inicio, b.fin, b.motivo)).fetchone()


@admin.delete("/bloqueos/{bloqueo_id}", status_code=204)
def quitar_bloqueo(bloqueo_id: UUID, db: Base) -> Response:
    with db.connection() as con:
        if not con.execute("DELETE FROM ocupaciones WHERE id = %s AND tipo = 'bloqueo'", (bloqueo_id,)).rowcount:
            raise HTTPException(404, "No existe ese bloqueo.")
        return Response(status_code=204)


@admin.get("/agenda")
def agenda(recurso_id: Annotated[m.Id, Query()], desde: date, hasta: date, db: Base) -> list[m.Ocupacion]:
    """Citas y bloqueos de un recurso entre dos fechas, en su hora local."""
    if not timedelta(0) <= hasta - desde <= timedelta(days=31):
        raise HTTPException(422, "El periodo va de 1 a 32 días.")
    with db.connection() as con:
        return con.execute(
            """SELECT o.id, o.tipo, o.recurso_id, o.servicio_id, o.inicio, o.fin, o.cliente, o.contacto, o.motivo, o.estado
               FROM ocupaciones o JOIN recursos r ON r.id = o.recurso_id
               WHERE o.recurso_id = %s
                 AND o.inicio < (%s::date + 1)::timestamp AT TIME ZONE r.zona
                 AND o.fin > %s::date::timestamp AT TIME ZONE r.zona
               ORDER BY o.inicio""",
            (recurso_id, hasta, desde),
        ).fetchall()


def error_de_base(_: Request, e: psycopg.Error) -> JSONResponse:
    if e.sqlstate in REGLAS:
        estado, codigo = REGLAS[e.sqlstate]
        return error(estado, codigo, e.diag.message_primary or "")
    if isinstance(e, psycopg.errors.ForeignKeyViolation):
        return error(422, "no_existe", "Uno de los identificadores no existe.")
    if isinstance(e, psycopg.errors.UniqueViolation):
        return error(409, "repetido", "Ya existe uno con ese nombre.")
    if isinstance(e, psycopg.errors.ExclusionViolation):
        return error(422, "horarios_empalmados", "Dos turnos del mismo día se enciman.")
    if isinstance(e, psycopg.errors.CheckViolation | psycopg.errors.DataError):
        return error(422, "dato_no_valido", "Algún dato no es válido.")
    # El detalle se queda en el registro, sin los datos de la persona; al cliente no le llega SQL.
    log.error("Error de la base: %s (%s)", type(e).__name__, e.sqlstate)
    if isinstance(e, psycopg.OperationalError):
        return error(503, "sin_servicio", "La base de datos no responde. Intenta más tarde.")
    return error(500, "interno", "Algo falló de nuestro lado.")


CODIGOS = {401: "sin_permiso", 404: "no_existe", 405: "metodo_no_permitido", 422: "dato_no_valido", 429: "demasiadas_peticiones"}


def crear(config: Config | None = None) -> FastAPI:
    config = config or leer()

    @asynccontextmanager
    async def vida(app: FastAPI):
        with ConnectionPool(
            config.base_datos,
            min_size=1,
            max_size=10,
            timeout=10,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row, "options": "-c statement_timeout=5000 -c lock_timeout=4000"},
        ) as pool:
            app.state.pool = pool
            yield

    app = FastAPI(title="Turno", version="1.0.0", description="Citas y reservaciones sin empalmes.", lifespan=vida)
    app.state.config = config
    app.state.limite = Limite(config.limite_por_minuto)
    app.include_router(publica)
    app.include_router(admin)

    app.add_exception_handler(psycopg.Error, error_de_base)
    app.add_exception_handler(PoolTimeout, lambda _, __: error(503, "sin_servicio", "Hay mucha demanda. Intenta de nuevo.", **{"Retry-After": "5"}))

    @app.exception_handler(ErrorHttp)
    async def de_http(_: Request, e: ErrorHttp):
        return error(e.status_code, CODIGOS.get(e.status_code, "error"), str(e.detail), **(e.headers or {}))

    @app.exception_handler(RequestValidationError)
    async def de_validacion(_: Request, e: RequestValidationError):
        # Dice qué campo está mal sin repetir lo que se mandó.
        partes = [f"{'.'.join(str(x) for x in d['loc'][1:]) or 'cuerpo'}: {d['msg']}" for d in e.errors()[:5]]
        return error(422, "dato_no_valido", "; ".join(partes))

    @app.middleware("http")
    async def cabeceras(peticion: Request, siguiente):
        r = await siguiente(peticion)
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["X-Frame-Options"] = "DENY"
        r.headers.setdefault("Cache-Control", "no-store")
        return r

    if config.origenes:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.origenes),
            allow_methods=["GET", "POST", "PATCH"],
            allow_headers=["Content-Type", "Idempotency-Key"],
        )
    return app
