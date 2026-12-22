import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    base_datos: str
    clave_admin: str
    origenes: tuple[str, ...]
    limite_por_minuto: int


def leer() -> Config:
    """La configuración sale solo del entorno; si falta algo esencial, no arranca."""
    base = os.environ.get("DATABASE_URL", "")
    clave = os.environ.get("CLAVE_ADMIN", "")
    if not base:
        raise RuntimeError("Falta DATABASE_URL.")
    if len(clave) < 24:
        raise RuntimeError("Falta CLAVE_ADMIN o tiene menos de 24 caracteres.")
    origenes = tuple(o.strip() for o in os.environ.get("ORIGENES", "").split(",") if o.strip())
    if "*" in origenes:
        raise RuntimeError("ORIGENES debe ser una lista de sitios, no «*».")
    return Config(base, clave, origenes, int(os.environ.get("LIMITE_POR_MINUTO", "30")))
