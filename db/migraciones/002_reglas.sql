-- Las reglas de reservación. Cada rechazo lleva su propio SQLSTATE para que quien llame
-- no tenga que leer el texto del mensaje:
--   TU001 no existe            TU004 el horario ya está ocupado
--   TU002 no da ese servicio   TU005 ya pasó o falta demasiado
--   TU003 fuera de horario     TU006 la clave de idempotencia ya se usó para otra cosa

-- Horas en las que puede empezar un servicio un día dado, sin contar lo ocupado.
CREATE FUNCTION inicios_posibles(p_recurso integer, p_servicio integer, p_fecha date)
RETURNS TABLE (inicio timestamptz, fin timestamptz, apartado tstzrange)
LANGUAGE sql STABLE AS $$
  SELECT i.instante,
         i.instante + make_interval(mins => s.duracion_min),
         tstzrange(i.instante, i.instante + make_interval(mins => s.duracion_min + s.margen_min))
  FROM recursos r
  JOIN recurso_servicio rs ON rs.recurso_id = r.id
  JOIN servicios s ON s.id = rs.servicio_id
  JOIN horarios h ON h.recurso_id = r.id AND h.dia = extract(isodow FROM p_fecha)
  CROSS JOIN LATERAL generate_series(
    p_fecha + h.abre,
    p_fecha + h.cierra - make_interval(mins => s.duracion_min),
    interval '15 minutes'
  ) AS g(local)
  CROSS JOIN LATERAL (SELECT g.local AT TIME ZONE r.zona AS instante) i
  WHERE r.id = p_recurso
    AND s.id = p_servicio
    -- Al adelantar el reloj hay horas locales que no existen: ese día no se ofrecen.
    AND i.instante AT TIME ZONE r.zona = g.local
    -- Y si el cambio de hora cae a media cita, el final también debe quedar dentro del turno.
    AND (i.instante + make_interval(mins => s.duracion_min)) AT TIME ZONE r.zona <= p_fecha + h.cierra;
$$;

CREATE FUNCTION disponibilidad(p_recurso integer, p_servicio integer, p_fecha date, p_ahora timestamptz DEFAULT now())
RETURNS TABLE (inicio timestamptz, fin timestamptz)
LANGUAGE sql STABLE AS $$
  SELECT p.inicio, p.fin
  FROM inicios_posibles(p_recurso, p_servicio, p_fecha) p
  WHERE p.inicio > p_ahora
    AND p.inicio <= p_ahora + interval '180 days'
    AND NOT EXISTS (
      SELECT 1 FROM ocupaciones o
      WHERE o.recurso_id = p_recurso AND o.estado = 'activa' AND o.apartado && p.apartado
    )
  ORDER BY p.inicio;
$$;

-- Bloquea la fila del recurso hasta el final de la transacción. Las reservaciones de un mismo recurso
-- pasan de una en una y las de recursos distintos no se estorban. La restricción de exclusión ya evita
-- los empalmes por sí sola; esto evita además que dos transacciones se bloqueen entre ellas.
CREATE FUNCTION tomar_recurso(p_recurso integer) RETURNS recursos
LANGUAGE plpgsql AS $$
DECLARE r recursos;
BEGIN
  SELECT * INTO r FROM recursos WHERE id = p_recurso FOR NO KEY UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'No existe ese recurso.' USING ERRCODE = 'TU001';
  END IF;
  RETURN r;
END $$;

-- Valida el inicio y devuelve el hueco completo (fin y margen incluidos).
CREATE FUNCTION hueco(r recursos, p_servicio integer, p_inicio timestamptz)
RETURNS TABLE (fin timestamptz, apartado tstzrange)
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM servicios WHERE id = p_servicio) THEN
    RAISE EXCEPTION 'No existe ese servicio.' USING ERRCODE = 'TU001';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM recurso_servicio WHERE recurso_id = r.id AND servicio_id = p_servicio) THEN
    RAISE EXCEPTION 'Ese recurso no da ese servicio.' USING ERRCODE = 'TU002';
  END IF;
  IF p_inicio <= now() THEN
    RAISE EXCEPTION 'Ese horario ya pasó.' USING ERRCODE = 'TU005';
  END IF;
  IF p_inicio > now() + interval '180 days' THEN
    RAISE EXCEPTION 'Solo se puede apartar con 180 días de anticipación.' USING ERRCODE = 'TU005';
  END IF;
  RETURN QUERY
    SELECT p.fin, p.apartado
    FROM inicios_posibles(r.id, p_servicio, (p_inicio AT TIME ZONE r.zona)::date) p
    WHERE p.inicio = p_inicio;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'A esa hora no se atiende ese servicio.' USING ERRCODE = 'TU003';
  END IF;
END $$;

CREATE FUNCTION apartar(
  p_recurso integer, p_servicio integer, p_inicio timestamptz,
  p_cliente text, p_contacto text, p_clave text DEFAULT NULL
) RETURNS ocupaciones
LANGUAGE plpgsql AS $$
DECLARE
  r recursos;
  h record;
  o ocupaciones;
  v_huella text := md5(jsonb_build_array(p_recurso, p_servicio, extract(epoch FROM p_inicio), p_cliente, p_contacto)::text);
BEGIN
  r := tomar_recurso(p_recurso);

  -- Un reintento con la misma clave recibe la misma cita, no una segunda.
  IF p_clave IS NOT NULL THEN
    SELECT * INTO o FROM ocupaciones WHERE clave = p_clave;
    IF FOUND THEN
      IF o.huella IS DISTINCT FROM v_huella THEN
        RAISE EXCEPTION 'Esa clave de idempotencia ya se usó con otros datos.' USING ERRCODE = 'TU006';
      END IF;
      RETURN o;
    END IF;
  END IF;

  SELECT * INTO h FROM hueco(r, p_servicio, p_inicio);

  INSERT INTO ocupaciones (tipo, recurso_id, servicio_id, inicio, fin, apartado, cliente, contacto, clave, huella)
  VALUES ('cita', p_recurso, p_servicio, p_inicio, h.fin, h.apartado, btrim(p_cliente), btrim(p_contacto), p_clave,
          CASE WHEN p_clave IS NOT NULL THEN v_huella END)
  RETURNING * INTO o;
  RETURN o;
EXCEPTION
  WHEN exclusion_violation THEN
    RAISE EXCEPTION 'Ese horario ya está ocupado.' USING ERRCODE = 'TU004';
  WHEN unique_violation THEN
    -- La misma clave, al mismo tiempo, en otro recurso.
    RAISE EXCEPTION 'Esa clave de idempotencia ya se usó con otros datos.' USING ERRCODE = 'TU006';
END $$;

-- Cambia la hora sin soltar el lugar anterior hasta tener el nuevo: o se mueve, o se queda como estaba.
CREATE FUNCTION mover(p_cita uuid, p_inicio timestamptz) RETURNS ocupaciones
LANGUAGE plpgsql AS $$
DECLARE
  r recursos;
  h record;
  o ocupaciones;
BEGIN
  SELECT * INTO o FROM ocupaciones WHERE id = p_cita AND tipo = 'cita';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'No existe esa cita.' USING ERRCODE = 'TU001';
  END IF;
  r := tomar_recurso(o.recurso_id);
  -- Con el recurso ya tomado, se vuelve a leer: pudo cancelarse mientras se esperaba el turno.
  SELECT * INTO o FROM ocupaciones WHERE id = p_cita FOR UPDATE;
  IF o.estado <> 'activa' OR o.inicio <= now() THEN
    RAISE EXCEPTION 'La cita ya pasó o está cancelada.' USING ERRCODE = 'TU005';
  END IF;
  SELECT * INTO h FROM hueco(r, o.servicio_id, p_inicio);
  UPDATE ocupaciones SET inicio = p_inicio, fin = h.fin, apartado = h.apartado WHERE id = p_cita RETURNING * INTO o;
  RETURN o;
EXCEPTION
  WHEN exclusion_violation THEN
    RAISE EXCEPTION 'Ese horario ya está ocupado.' USING ERRCODE = 'TU004';
END $$;

-- Cancelar dos veces da lo mismo que cancelar una.
CREATE FUNCTION cancelar(p_cita uuid) RETURNS ocupaciones
LANGUAGE plpgsql AS $$
DECLARE o ocupaciones;
BEGIN
  SELECT * INTO o FROM ocupaciones WHERE id = p_cita AND tipo = 'cita' FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'No existe esa cita.' USING ERRCODE = 'TU001';
  END IF;
  IF o.estado = 'cancelada' THEN
    RETURN o;
  END IF;
  IF o.inicio <= now() THEN
    RAISE EXCEPTION 'La cita ya pasó.' USING ERRCODE = 'TU005';
  END IF;
  UPDATE ocupaciones SET estado = 'cancelada' WHERE id = p_cita RETURNING * INTO o;
  RETURN o;
END $$;

-- Cierra un periodo (vacaciones, comida). No cancela citas: si hay una dentro, se rechaza.
CREATE FUNCTION bloquear(p_recurso integer, p_inicio timestamptz, p_fin timestamptz, p_motivo text DEFAULT NULL)
RETURNS ocupaciones
LANGUAGE plpgsql AS $$
DECLARE o ocupaciones;
BEGIN
  PERFORM tomar_recurso(p_recurso);
  INSERT INTO ocupaciones (tipo, recurso_id, inicio, fin, apartado, motivo)
  VALUES ('bloqueo', p_recurso, p_inicio, p_fin, tstzrange(p_inicio, p_fin), p_motivo)
  RETURNING * INTO o;
  RETURN o;
EXCEPTION
  WHEN exclusion_violation THEN
    RAISE EXCEPTION 'Hay citas o bloqueos en ese periodo.' USING ERRCODE = 'TU004';
END $$;
