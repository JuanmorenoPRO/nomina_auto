// Tipos espejo de los schemas del backend.

export type Rol = "operador" | "contadora" | "admin";

export interface Usuario {
  id: string | null;
  email: string;
  rol: Rol;
  activo: boolean;
}

export interface RegistroAuditoria {
  usuario_email: string;
  accion: string;
  entidad: string;
  entidad_id: string;
  antes: Record<string, unknown> | null;
  despues: Record<string, unknown> | null;
  timestamp: string;
}

export interface ConceptoFijo {
  nombre: string;
  valor: number;
  tipo: "devengado" | "deduccion";
  salarial: boolean;
}

export interface ConfigUnidad {
  estrategia_extras: string | null;
  factores_override: Record<string, string>;
  conceptos_fijos: ConceptoFijo[];
}

export interface Unidad {
  id: string;
  nombre: string;
  nit: string;
  activa: boolean;
  descuenta_seguridad_social: boolean;
  config: ConfigUnidad;
}

export interface ConceptoManual {
  id: string;
  empleado_id: string;
  periodo_id: string;
  tipo: "devengado" | "deduccion";
  nombre: string;
  valor: number;
  salarial: boolean;
}

export interface Empleado {
  id: string;
  unidad_id: string;
  nombre: string;
  tipo_documento: string;
  documento: string;
  cargo: string;
  salario_base: number;
  activo: boolean;
  incapacitado: boolean;
  ocasional: boolean;
  /** Opcional: si cae dentro del semestre, la prima cuenta los días desde ahí. */
  fecha_ingreso: string | null;
}

export interface AjusteQuincena {
  empleado_id: string;
  periodo_id: string;
  quincena_incompleta: boolean;
  sin_extras: boolean;
  auxilio_por_dias_laborados: boolean;
  pagar_dia_31: boolean;
  no_devengar_auxilio: boolean;
  no_descontar_seguridad_social: boolean;
  dias_no_remunerados: number;
}

/** Novedad de un día sin turno (sin novedad = descanso). Le quita ese día al
 *  auxilio de transporte; no toca el tiempo ordinario. */
export type TipoNovedadDia = "incapacidad" | "no_laboro";

export interface NovedadDia {
  empleado_id: string;
  fecha: string;
  tipo: TipoNovedadDia;
}

export interface Periodo {
  id: string;
  fecha_inicio: string;
  fecha_fin: string;
  estado: "abierto" | "liquidado" | "cerrado";
}

export interface Turno {
  id: string;
  empleado_id: string;
  fecha: string;
  hora_inicio: string;
  hora_fin: string;
  cruza_medianoche: boolean;
  /** Minutos de «jornada ordinaria»: el turno se registró para cuadrar las
   *  horas de la quincena, no porque se trabajara. Esos primeros minutos no
   *  pagan recargo festivo ni nocturno; solo el excedente cuenta como extra.
   *  null = turno normal. */
  minutos_jornada_ordinaria: number | null;
}

/** Una fila del reporte de importación de turnos: qué haría (o hizo) la hoja
 *  de un empleado. */
export interface HojaImportada {
  hoja: string;
  documento: string;
  empleado: string;
  turnos_creados: number;
  turnos_borrados: number;
  horas: string;
  marcas: Record<string, boolean>;
}

export interface ErrorImportacion {
  hoja: string;
  fila: number | null;
  mensaje: string;
}

/** Resultado de importar la plantilla de turnos. `aplicado: false` es la
 *  previsualización o el rechazo: no se guardó nada. */
export interface ReporteImportacion {
  aplicado: boolean;
  hojas: HojaImportada[];
  ignoradas: string[];
  errores: ErrorImportacion[];
}

export interface Parametro {
  codigo: string;
  valor: string;
  vigente_desde: string;
  vigente_hasta: string | null;
  norma: string;
}

/** Par de parámetros acoplados que no cuadran en un tramo de fechas. */
export interface Incoherencia {
  desde: string;
  hasta: string | null;
  detalle: string;
}

export interface Festivo {
  fecha: string;
  nombre: string;
  origen: "ley" | "manual";
}

export interface Concepto {
  codigo: string;
  nombre: string;
  minutos: number;
  horas: string;
  factor: string | null;
  componentes: Record<string, string>;
  valor: number;
}

export interface LiquidacionEmpleado {
  empleado_id: string;
  nombre: string;
  documento: string;
  salario_mensual: number;
  tarifa_hora: string;
  conceptos: Concepto[];
  deducciones: Concepto[];
  total_devengado: number;
  total_deducciones: number;
  neto_a_pagar: number;
  total: number;
  /** Aviso, no un valor liquidado: horas no-extra que el salario no alcanza a cubrir. */
  horas_sin_hora_base: string;
  /** Aviso: horas del día 31 que quedaron como extras y no entraron en DIA 31. */
  horas_dia_31_bloqueadas: string;
  /** DIAS LAB / INCAPACIDAD del comprobante; null = liquidación anterior al dato. */
  dias_laborados: number | null;
  dias_incapacidad: number | null;
}

export interface Liquidacion {
  id: string;
  periodo: Periodo;
  unidad: Unidad;
  version: number;
  creada_en: string;
  empleados: LiquidacionEmpleado[];
  total: number;
}

/** Fila del cuadro de la prima de servicios (junio/diciembre), antes de liquidar. */
export interface PrimaPrevia {
  empleado_id: string;
  nombre: string;
  documento: string;
  fecha_ingreso: string | null;
  semestre_desde: string;
  semestre_hasta: string;
  /** Días del semestre antes de descontar (desde el inicio o el ingreso). */
  dias_semestre: number;
  /** Precarga: días no remunerados marcados en las quincenas del semestre. */
  dias_descontar: number;
  dias: number;
  base_mensual: number;
  quincenas_promediadas: number;
  valor: number;
  /** valor = base_mensual × días × factor_diario (decimal como texto). */
  factor_diario: string;
}

export interface PrimaSolicitud {
  empleado_id: string;
  dias_descontar: number;
  base_mensual: number;
}
