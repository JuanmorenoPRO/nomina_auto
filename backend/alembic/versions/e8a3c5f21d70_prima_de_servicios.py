"""prima de servicios: fecha_ingreso en empleado y parámetro prima_dias_salario_anio

- `empleado.fecha_ingreso` (nullable): la prima es proporcional al tiempo trabajado
  en el semestre; si el empleado ingresó dentro del semestre, los días arrancan ahí.
  NULL = vinculado desde antes (semestre completo).
- Parámetro `prima_dias_salario_anio = 30` (CST art. 306, mod. Ley 1788/2016).
  `sembrar_parametros` es idempotente por código y sí agregaría el código nuevo,
  pero las bases ya en uso no vuelven a sembrar: se inserta aquí si no existe.

Revision ID: e8a3c5f21d70
Revises: d4b7e2a91c06
"""

import uuid
from collections.abc import Sequence
from datetime import date

import sqlalchemy as sa
from alembic import op

revision: str = "e8a3c5f21d70"
down_revision: str | None = "d4b7e2a91c06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODIGO = "prima_dias_salario_anio"

parametro = sa.table(
    "parametro_legal",
    sa.column("id", sa.Uuid()),
    sa.column("codigo", sa.String()),
    sa.column("valor", sa.String()),
    sa.column("vigente_desde", sa.Date()),
    sa.column("vigente_hasta", sa.Date()),
    sa.column("norma", sa.String()),
)


def upgrade() -> None:
    op.add_column("empleado", sa.Column("fecha_ingreso", sa.Date(), nullable=True))
    conexion = op.get_bind()
    existe = conexion.execute(
        sa.select(parametro.c.id).where(parametro.c.codigo == CODIGO)
    ).first()
    if existe is None:
        conexion.execute(
            parametro.insert().values(
                id=uuid.uuid4(),
                codigo=CODIGO,
                valor="30",
                vigente_desde=date(2000, 1, 1),
                vigente_hasta=None,
                norma="CST art. 306 (mod. Ley 1788/2016)",
            )
        )


def downgrade() -> None:
    op.get_bind().execute(parametro.delete().where(parametro.c.codigo == CODIGO))
    with op.batch_alter_table("empleado") as batch:
        batch.drop_column("fecha_ingreso")
