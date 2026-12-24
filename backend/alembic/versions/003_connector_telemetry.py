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
    op.add_column("risk_settings", sa.Column("trading_hours_start", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("risk_settings", sa.Column("trading_hours_end", sa.Integer(), nullable=False, server_default="23"))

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
    op.create_index("ix_connector_telemetry_user_id", "connector_telemetry", ["user_id"])
    op.create_index("ix_connector_telemetry_mt5_account_id", "connector_telemetry", ["mt5_account_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_connector_telemetry_mt5_account_id", table_name="connector_telemetry")
    op.drop_index("ix_connector_telemetry_user_id", table_name="connector_telemetry")
    op.drop_table("connector_telemetry")
    op.drop_column("risk_settings", "trading_hours_end")
    op.drop_column("risk_settings", "trading_hours_start")
