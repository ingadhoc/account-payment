<<<<<<< HEAD
||||||| MERGE BASE
=======
"""
Pre-migration script for account_payment_pro 19.0.2.0.0
=========================================================

Qué supone:
  - Existe la tabla account_payment con las columnas del modelo anterior.

Qué garantiza al terminar:
  - counterpart_exchange_rate, force_amount_company_currency,
    write_off_amount y unreconciled_amount quedan respaldadas por renombre
    en x_bkp_*. Renombrar no reescribe la tabla, y Odoo no borra las x_bkp_*
    al final del -u, como sí hace con las columnas de campos que ya no existen.
  - Las nuevas columnas almacenadas (accounting_rate, counterpart_rate,
    counterpart_currency_amount, write_off_amount, unreconciled_amount,
    multi_currency_warning_dismissed)
    existen para evitar que el ORM encole un recompute masivo al cargar el
    módulo nuevo. Las que llevan valor inicial se crean con DEFAULT y se les
    saca enseguida: en PostgreSQL 11+ eso no reescribe la tabla.
  - No se hacen transformaciones de valores aquí; el post-migrate se
    encarga de toda la lógica de conversión.
"""

import logging

from openupgradelib import openupgrade

_logger = logging.getLogger(__name__)


def _add_column_with_default(cr, column, column_type, default):
    # A constant DEFAULT fills existing rows without rewriting the table (PG 11+).
    cr.execute(f"ALTER TABLE account_payment ADD COLUMN {column} {column_type} DEFAULT {default}")  # pylint: disable=sql-injection
    cr.execute(f"ALTER TABLE account_payment ALTER COLUMN {column} DROP DEFAULT")  # pylint: disable=sql-injection
    _logger.info("account_payment_pro: pre-created %s column with initial value %s", column, default)


def migrate(cr, version):
    if not version:
        return

    # ── 0. Sentinel de migración ──────────────────────────────────────────────
    # Marca todas las filas existentes como "migradas". El post-migrate filtra
    # cada UPDATE por esta columna para que pagos creados después de la
    # migración nunca sean tocados, incluso si el post se re-ejecuta.
    if not openupgrade.column_exists(cr, "account_payment", "x_bkp_migrated"):
        _add_column_with_default(cr, "x_bkp_migrated", "boolean", "TRUE")

    # ── 1. Respaldo por renombre de las columnas originales ───────────────────
    # Los x_bkp_ son write-once: si ya existen, un reintento no los pisa.
    for col in (
        "counterpart_exchange_rate",
        "force_amount_company_currency",
        "write_off_amount",
        "unreconciled_amount",
    ):
        if openupgrade.column_exists(cr, "account_payment", col) and not openupgrade.column_exists(
            cr, "account_payment", f"x_bkp_{col}"
        ):
            openupgrade.rename_columns(cr, {"account_payment": [(col, f"x_bkp_{col}")]})
            _logger.info("account_payment_pro: renamed %s → x_bkp_%s", col, col)
    for col in ("write_off_amount", "unreconciled_amount"):
        if not openupgrade.column_exists(cr, "account_payment", col):
            _add_column_with_default(cr, col, "numeric", "0")

    # ── 2. Pre-crear counterpart_rate ─────────────────────────────────────────
    # El post-migrate la calcula desde x_bkp_counterpart_exchange_rate.
    if not openupgrade.column_exists(cr, "account_payment", "counterpart_rate"):
        _add_column_with_default(cr, "counterpart_rate", "numeric", "1.0")

    # ── 3. Pre-crear accounting_rate ──────────────────────────────────────────
    # Campo nuevo store=True. Arranca en 1.0 (misma moneda); el post-migrate
    # corrige los pagos en otra moneda.
    if not openupgrade.column_exists(cr, "account_payment", "accounting_rate"):
        _add_column_with_default(cr, "accounting_rate", "numeric", "1.0")

    # ── 4. Pre-crear counterpart_currency_amount ──────────────────────────────
    # Era compute sin store=True → no existía columna. Ahora es store=True.
    # Crear la columna evita el recompute masivo. Los valores los pone el post.
    if not openupgrade.column_exists(cr, "account_payment", "counterpart_currency_amount"):
        cr.execute("ALTER TABLE account_payment ADD COLUMN counterpart_currency_amount numeric")
        _logger.info("account_payment_pro: pre-created counterpart_currency_amount column")

    # ── 5. Pre-crear multi_currency_warning_dismissed ─────────────────────────
    # Campo nuevo compute store=True que siempre calcula False. Con la columna
    # ya creada el ORM no lo recalcula sobre todos los pagos; NULL se lee False.
    if not openupgrade.column_exists(cr, "account_payment", "multi_currency_warning_dismissed"):
        cr.execute("ALTER TABLE account_payment ADD COLUMN multi_currency_warning_dismissed boolean")
        _logger.info("account_payment_pro: pre-created multi_currency_warning_dismissed column")

>>>>>>> FORWARD PORTED
