"""Aplica en orden las migraciones que falten. Se puede correr las veces que sea.

python -m turno.migrar             solo la estructura
python -m turno.migrar --ejemplo   además, datos ficticios si la base está vacía
"""

import os
import sys
from pathlib import Path

import psycopg

DB = Path(__file__).resolve().parent.parent / "db"


def migrar(url: str, ejemplo: bool = False) -> list[str]:
    nuevas = []
    with psycopg.connect(url) as con:
        # Si dos copias de la API arrancan juntas, una espera a la otra.
        con.execute("SELECT pg_advisory_xact_lock(hashtext('turno:migraciones'))")
        con.execute("CREATE TABLE IF NOT EXISTS migraciones (nombre text PRIMARY KEY, aplicada timestamptz NOT NULL DEFAULT now())")
        hechas = {n for (n,) in con.execute("SELECT nombre FROM migraciones")}
        for archivo in sorted((DB / "migraciones").glob("*.sql")):
            if archivo.name in hechas:
                continue
            con.execute(archivo.read_text(encoding="utf-8"))
            con.execute("INSERT INTO migraciones (nombre) VALUES (%s)", (archivo.name,))
            nuevas.append(archivo.name)
        if ejemplo and not con.execute("SELECT EXISTS (SELECT 1 FROM recursos)").fetchone()[0]:
            con.execute((DB / "ejemplo.sql").read_text(encoding="utf-8"))
            nuevas.append("ejemplo.sql")
    return nuevas


if __name__ == "__main__":
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("Falta DATABASE_URL.")
    for nombre in migrar(url, "--ejemplo" in sys.argv[1:]) or ["(nada nuevo)"]:
        print(nombre)
