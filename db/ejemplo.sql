-- Datos ficticios para probar: un consultorio con dos dentistas y una sala de rayos X.
INSERT INTO servicios (nombre, duracion_min, margen_min) VALUES
  ('Consulta', 30, 0), ('Limpieza dental', 45, 15), ('Radiografía', 15, 0);
INSERT INTO recursos (nombre) VALUES ('Dra. Salas'), ('Dr. Ibarra'), ('Sala de rayos X');
INSERT INTO recurso_servicio (recurso_id, servicio_id) VALUES (1, 1), (1, 2), (2, 1), (2, 2), (3, 3);
INSERT INTO horarios (recurso_id, dia, abre, cierra)
  SELECT 1, d, t.abre, t.cierra FROM generate_series(1, 5) d, (VALUES (time '09:00', time '14:00'), (time '16:00', time '19:00')) t(abre, cierra);
INSERT INTO horarios (recurso_id, dia, abre, cierra) SELECT 2, d, '10:00', '18:00' FROM generate_series(1, 6) d;
INSERT INTO horarios (recurso_id, dia, abre, cierra) SELECT 3, d, '09:00', '19:00' FROM generate_series(1, 6) d;
