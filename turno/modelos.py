from datetime import date, datetime, time
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import available_timezones

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

Nombre = Annotated[str, Field(min_length=1, max_length=80)]
Id = Annotated[int, Field(ge=1, le=2_147_483_647)]


class Entrada(BaseModel):
    """Lo que manda el cliente: sin campos de más y sin espacios a los lados."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def sin_nulos(cls, v):
        # PostgreSQL no acepta el carácter nulo en texto: mejor un 422 que un error de la base.
        if isinstance(v, str) and "\x00" in v:
            raise ValueError("contiene un carácter no permitido")
        return v


class ServicioNuevo(Entrada):
    nombre: Nombre
    duracion_min: Annotated[int, Field(ge=5, le=480)]
    margen_min: Annotated[int, Field(ge=0, le=120)] = 0


class Servicio(BaseModel):
    id: int
    nombre: str
    duracion_min: int
    margen_min: int


class Turno(Entrada):
    dia: Annotated[int, Field(ge=1, le=7, description="1 = lunes, 7 = domingo")]
    abre: time
    cierra: time


class RecursoNuevo(Entrada):
    nombre: Nombre
    zona: str = "America/Mexico_City"
    servicios: Annotated[list[Id], Field(min_length=1, max_length=100)]
    horarios: Annotated[list[Turno], Field(min_length=1, max_length=50)]

    @field_validator("zona")
    @classmethod
    def zona_valida(cls, v: str) -> str:
        if v not in available_timezones():
            raise ValueError("no es una zona horaria conocida, por ejemplo America/Tijuana")
        return v


class Recurso(BaseModel):
    id: int
    nombre: str
    zona: str
    servicios: list[int]


class Hueco(BaseModel):
    inicio: datetime
    fin: datetime


class Disponibilidad(BaseModel):
    recurso_id: int
    servicio_id: int
    fecha: date
    zona: str
    huecos: list[Hueco]


class CitaNueva(Entrada):
    recurso_id: Id
    servicio_id: Id
    inicio: Annotated[AwareDatetime, Field(description="Con zona, por ejemplo 2027-01-15T10:00:00-06:00")]
    cliente: Nombre
    contacto: Annotated[str, Field(min_length=3, max_length=120, description="Teléfono o correo")]


class Mover(Entrada):
    inicio: AwareDatetime


class Cita(BaseModel):
    id: UUID
    recurso_id: int
    servicio_id: int
    inicio: datetime
    fin: datetime
    cliente: str
    estado: Literal["activa", "cancelada"]


class BloqueoNuevo(Entrada):
    recurso_id: Id
    inicio: AwareDatetime
    fin: AwareDatetime
    motivo: Annotated[str, Field(max_length=200)] | None = None


class Ocupacion(BaseModel):
    """Lo que ve la administración: citas y bloqueos, con el contacto."""

    id: UUID
    tipo: Literal["cita", "bloqueo"]
    recurso_id: int
    servicio_id: int | None
    inicio: datetime
    fin: datetime
    cliente: str | None
    contacto: str | None
    motivo: str | None
    estado: Literal["activa", "cancelada"]


class Error(BaseModel):
    codigo: str
    mensaje: str
