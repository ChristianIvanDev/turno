import { PGlite, type Results } from '@electric-sql/pglite';
import { btree_gist } from '@electric-sql/pglite/contrib/btree_gist';
// Los mismos archivos que aplica la API en el servidor: aquí no hay una copia de las reglas.
import esquema from '../../db/migraciones/001_esquema.sql?raw';
import reglas from '../../db/migraciones/002_reglas.sql?raw';
import ejemplo from '../../db/ejemplo.sql?raw';

export const ZONA = 'America/Mexico_City';

export interface Servicio { id: number; nombre: string; duracion_min: number; margen_min: number }
export interface Recurso { id: number; nombre: string; servicios: number[] }
export interface Hueco { inicio: Date; fin: Date }
export interface Cita { id: string; recurso_id: number; servicio_id: number; inicio: Date; fin: Date; cliente: string; estado: string; margen: Date }

/** Un rechazo de las reglas, con el SQLSTATE que pone la función de la base. */
export class Rechazo extends Error {
  codigo: string;
  constructor(codigo: string, mensaje: string) {
    super(mensaje);
    this.codigo = codigo;
  }
}

/** La misma traducción que hace turno/api.py. */
export const HTTP: Record<string, number> = { TU001: 404, TU002: 422, TU003: 422, TU004: 409, TU005: 422, TU006: 409 };

export async function abrir(): Promise<PGlite> {
  const db = await PGlite.create({ extensions: { btree_gist } });
  await db.exec(esquema);
  await db.exec(reglas);
  await db.exec(ejemplo);
  return db;
}

export async function consultar<T>(db: PGlite, sql: string, params: unknown[] = []): Promise<T[]> {
  try {
    const r: Results<T> = await db.query<T>(sql, params);
    return r.rows;
  } catch (e) {
    const { code, message } = e as { code?: string; message: string };
    if (code && code in HTTP) throw new Rechazo(code, message);
    throw e;
  }
}

const CITA = 'id, recurso_id, servicio_id, inicio, fin, cliente, estado, upper(apartado) AS margen';

export const servicios = (db: PGlite) => consultar<Servicio>(db, 'SELECT id, nombre, duracion_min, margen_min FROM servicios ORDER BY id');
export const recursos = (db: PGlite) =>
  consultar<Recurso>(db, 'SELECT r.id, r.nombre, array_agg(rs.servicio_id ORDER BY rs.servicio_id) AS servicios FROM recursos r JOIN recurso_servicio rs ON rs.recurso_id = r.id GROUP BY r.id ORDER BY r.id');
export const disponibilidad = (db: PGlite, recurso: number, servicio: number, fecha: string) =>
  consultar<Hueco>(db, 'SELECT inicio, fin FROM disponibilidad($1, $2, $3)', [recurso, servicio, fecha]);
export const apartar = async (db: PGlite, recurso: number, servicio: number, inicio: Date, cliente: string) =>
  (await consultar<Cita>(db, `SELECT ${CITA} FROM apartar($1, $2, $3, $4, $5)`, [recurso, servicio, inicio, cliente, 'demo@ejemplo.test']))[0];
export const mover = async (db: PGlite, id: string, inicio: Date) => (await consultar<Cita>(db, `SELECT ${CITA} FROM mover($1, $2)`, [id, inicio]))[0];
export const cancelar = async (db: PGlite, id: string) => (await consultar<Cita>(db, `SELECT ${CITA} FROM cancelar($1)`, [id]))[0];
export const agenda = (db: PGlite, fecha: string) =>
  consultar<Cita>(db, `SELECT ${CITA} FROM ocupaciones WHERE estado = 'activa' AND (inicio AT TIME ZONE '${ZONA}')::date = $1 ORDER BY inicio`, [fecha]);

/** Los próximos días de lunes a sábado, desde mañana, en la fecha local del consultorio. */
export function proximosDias(cuantos: number, ahora = new Date()): string[] {
  const hoy = new Intl.DateTimeFormat('sv', { timeZone: ZONA }).format(ahora);
  const d = new Date(`${hoy}T12:00:00Z`);
  const dias: string[] = [];
  while (dias.length < cuantos) {
    d.setUTCDate(d.getUTCDate() + 1);
    if (d.getUTCDay() !== 0) dias.push(d.toISOString().slice(0, 10));
  }
  return dias;
}

/** Unas cuantas citas en los primeros días, para que la agenda no empiece vacía. */
export async function sembrar(db: PGlite, dias: string[]) {
  const nombres = ['Ana Prado', 'Luis Mena', 'Sofía Rentería', 'Jorge Landa', 'Elena Coss', 'Raúl Pineda'];
  const plan: [recurso: number, servicio: number, hueco: number][] = [[1, 1, 2], [1, 2, 9], [2, 2, 1], [2, 1, 12], [3, 3, 6], [3, 3, 14]];
  for (const [n, dia] of dias.slice(0, 4).entries())
    for (const [i, [recurso, servicio, hueco]] of plan.entries()) {
      const libres = await disponibilidad(db, recurso, servicio, dia);
      const h = libres[(hueco + n * 3) % Math.max(1, libres.length)];
      if (h) await apartar(db, recurso, servicio, h.inicio, nombres[(i + n) % nombres.length]);
    }
}

export interface Carrera { ingenuo: boolean[]; turno: boolean[]; inicio: Date }

/**
 * La misma hora pedida `n` veces, de dos maneras:
 * - ingenua: preguntar si está libre y, si lo está, insertar. Entre la pregunta y el INSERT se cuelan las demás.
 * - Turno: una sola llamada a apartar(), con la restricción de exclusión detrás.
 */
export async function carrera(db: PGlite, recurso: number, servicio: number, h: Hueco, n: number): Promise<Carrera> {
  await db.exec('CREATE TEMP TABLE IF NOT EXISTS sin_restriccion (recurso_id int, inicio timestamptz, fin timestamptz); TRUNCATE sin_restriccion');
  const ingenuo = await Promise.all(
    Array.from({ length: n }, async () => {
      const choca = await consultar(db, 'SELECT 1 FROM sin_restriccion WHERE recurso_id = $1 AND inicio < $3 AND fin > $2', [recurso, h.inicio, h.fin]);
      if (choca.length) return false;
      await consultar(db, 'INSERT INTO sin_restriccion VALUES ($1, $2, $3)', [recurso, h.inicio, h.fin]);
      return true;
    }),
  );
  const turno = await Promise.all(
    Array.from({ length: n }, (_, i) =>
      apartar(db, recurso, servicio, h.inicio, `Solicitud ${i + 1}`).then(
        () => true,
        (e) => {
          if (e instanceof Rechazo && e.codigo === 'TU004') return false;
          throw e;
        },
      ),
    ),
  );
  return { ingenuo, turno, inicio: h.inicio };
}
