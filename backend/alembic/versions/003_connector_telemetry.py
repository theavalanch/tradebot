"""Add trading hours on risk_settings and connector_telemetry cache.

Revision ID: 004_connector_telemetry
Revises: 003_account_trading_auth
"""
from alembic import op
import sqlalchemy as sa

revision = "004_connector_telemetry"
down_revision = "003_account_trading_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    risk_cols = {c["name"] for c in insp.get_columns("risk_settings")} if "risk_settings" in existing_tables else set()
    if "trading_hours_start" not in risk_cols:
        op.add_column("risk_settings", sa.Column("trading_hours_start", sa.Integer(), nullable=False, server_default="0"))
    if "trading_hours_end" not in risk_cols:
        op.add_column("risk_settings", sa.Column("trading_hours_end", sa.Integer(), nullable=False, server_default="23"))

    if "connector_telemetry" not in existing_tables:
        op.create_table(
            "connector_telemetry",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("mt5_account_id", sa.String(36), sa.ForeignKey("mt5_accounts.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("open_positions_json", sa.Text(), nullable=False),
            sa.Column("historical_deals_json", sa.Text(), nullable=False),
            sa.Column("market_data_json", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    ct_indexes = {idx["name"] for idx in insp.get_indexes("connector_telemetry")} if "connector_telemetry" in set(sa.inspect(bind).get_table_names()) else set()
    if "ix_connector_telemetry_user_id" not in ct_indexes:
        op.create_index("ix_connector_telemetry_user_id", "connector_telemetry", ["user_id"])
    if "ix_connector_telemetry_mt5_account_id" not in ct_indexes:
        op.create_index("ix_connector_telemetry_mt5_account_id", "connector_telemetry", ["mt5_account_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_connector_telemetry_mt5_account_id", table_name="connector_telemetry")
    op.drop_index("ix_connector_telemetry_user_id", table_name="connector_telemetry")
    op.drop_table("connector_telemetry")
    op.drop_column("risk_settings", "trading_hours_end")
    op.drop_column("risk_settings", "trading_hours_start")
