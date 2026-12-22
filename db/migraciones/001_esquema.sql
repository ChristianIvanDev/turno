-- btree_gist permite mezclar «=» (recurso) y «&&» (rango de tiempo) en una misma restricción.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE servicios (
  id           integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  nombre       text NOT NULL UNIQUE CHECK (length(btrim(nombre)) BETWEEN 1 AND 80),
  duracion_min integer NOT NULL CHECK (duracion_min BETWEEN 5 AND 480),
  -- Tiempo que el recurso queda ocupado después de la cita (limpieza, notas, traslado).
  margen_min   integer NOT NULL DEFAULT 0 CHECK (margen_min BETWEEN 0 AND 120)
);

-- Lo que se aparta: una persona, una sala, un equipo.
CREATE TABLE recursos (
  id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  nombre text NOT NULL UNIQUE CHECK (length(btrim(nombre)) BETWEEN 1 AND 80),
  zona   text NOT NULL DEFAULT 'America/Mexico_City'
);

CREATE TABLE recurso_servicio (
  recurso_id  integer NOT NULL REFERENCES recursos ON DELETE CASCADE,
  servicio_id integer NOT NULL REFERENCES servicios ON DELETE CASCADE,
  PRIMARY KEY (recurso_id, servicio_id)
);

-- Horario semanal, en la hora local del recurso. Puede haber varios turnos por día.
CREATE TABLE horarios (
  id         integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  recurso_id integer NOT NULL REFERENCES recursos ON DELETE CASCADE,
  dia        smallint NOT NULL CHECK (dia BETWEEN 1 AND 7), -- 1 = lunes, 7 = domingo (ISO)
  abre       time NOT NULL,
  cierra     time NOT NULL,
  CHECK (abre < cierra),
  CONSTRAINT horarios_sin_empalmes EXCLUDE USING gist (
    recurso_id WITH =,
    dia WITH =,
    int4range(extract(epoch FROM abre)::integer, extract(epoch FROM cierra)::integer) WITH &&
  )
);

-- Citas y bloqueos (vacaciones, comidas) viven en la misma tabla a propósito:
-- así una sola restricción impide que una cita caiga sobre otra cita o sobre un bloqueo.
CREATE TABLE ocupaciones (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tipo        text NOT NULL CHECK (tipo IN ('cita', 'bloqueo')),
  recurso_id  integer NOT NULL REFERENCES recursos,
  servicio_id integer REFERENCES servicios,
  inicio      timestamptz NOT NULL,
  fin         timestamptz NOT NULL,
  apartado    tstzrange NOT NULL, -- de inicio a fin, más el margen del servicio
  cliente     text CHECK (length(btrim(cliente)) BETWEEN 1 AND 80),
  contacto    text CHECK (length(btrim(contacto)) BETWEEN 3 AND 120),
  motivo      text CHECK (length(motivo) <= 200),
  estado      text NOT NULL DEFAULT 'activa' CHECK (estado IN ('activa', 'cancelada')),
  clave       text UNIQUE CHECK (length(clave) BETWEEN 8 AND 100), -- Idempotency-Key
  huella      text, -- resumen de lo pedido con esa clave
  creada      timestamptz NOT NULL DEFAULT now(),
  CHECK (inicio < fin),
  CHECK (apartado @> tstzrange(inicio, fin)),
  CHECK (tipo = 'bloqueo' OR (servicio_id IS NOT NULL AND cliente IS NOT NULL AND contacto IS NOT NULL)),
  -- El corazón de Turno: PostgreSQL rechaza dos apartados activos que se crucen en el mismo recurso,
  -- sin importar cuántas conexiones lo intenten a la vez ni desde qué programa.
  CONSTRAINT ocupaciones_sin_empalmes EXCLUDE USING gist (
    recurso_id WITH =,
    apartado WITH &&
  ) WHERE (estado = 'activa')
);

CREATE INDEX ocupaciones_agenda ON ocupaciones (recurso_id, inicio);
