import type { PGlite } from '@electric-sql/pglite';
import { beforeAll, expect, it } from 'vitest';
import { abrir, agenda, apartar, cancelar, carrera, disponibilidad, mover, proximosDias, Rechazo, sembrar } from './base';

let db: PGlite;
const dias = proximosDias(8);
beforeAll(async () => { db = await abrir(); }, 60_000);

const lunes = () => dias.find((d) => new Date(`${d}T12:00:00Z`).getUTCDay() === 1)!;

it('los días siguen el calendario del consultorio y saltan los domingos', () => {
  // 03:00 UTC del domingo 27 todavía es sábado 26 en la Ciudad de México
  expect(proximosDias(3, new Date('2026-12-27T03:00:00Z'))).toEqual(['2026-12-28', '2026-12-29', '2026-12-30']);
});

it('el PostgreSQL del navegador aplica las mismas reglas', async () => {
  const [h] = await disponibilidad(db, 1, 1, lunes());
  const c = await apartar(db, 1, 1, h.inicio, 'Ana');
  await expect(apartar(db, 1, 1, h.inicio, 'Luis')).rejects.toMatchObject({ codigo: 'TU004' });
  await expect(apartar(db, 1, 3, h.inicio, 'Luis')).rejects.toBeInstanceOf(Rechazo);
  const libres = await disponibilidad(db, 1, 1, lunes());
  expect(libres.some((x) => +x.inicio === +h.inicio)).toBe(false);
  await mover(db, c.id, libres[3].inicio);
  expect((await cancelar(db, c.id)).estado).toBe('cancelada');
  expect((await disponibilidad(db, 1, 1, lunes()))[0].inicio).toEqual(h.inicio);
});

it('la carrera: preguntar e insertar deja pasar repetidas; Turno, una', async () => {
  const [h] = await disponibilidad(db, 2, 1, lunes());
  const r = await carrera(db, 2, 1, h, 50);
  expect(r.ingenuo.filter(Boolean).length).toBeGreaterThan(1);
  expect(r.turno.filter(Boolean).length).toBe(1);
});

it('la agenda de ejemplo no queda vacía', async () => {
  await sembrar(db, dias);
  for (const d of dias.slice(0, 4)) expect((await agenda(db, d)).length).toBeGreaterThan(1);
});
