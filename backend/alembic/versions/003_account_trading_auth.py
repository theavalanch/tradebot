"""Add explicit per-account trading authorization.

Revision ID: 003_account_trading_auth
Revises: 002_connector_execution
"""
from alembic import op
import sqlalchemy as sa

revision = "003_account_trading_auth"
down_revision = "002_connector_execution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "account_trading_authorizations" not in existing_tables:
        op.create_table(
            "account_trading_authorizations",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("mt5_account_id", sa.String(36), sa.ForeignKey("mt5_accounts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("mode", sa.String(24), nullable=False, server_default="ANALYSIS_ONLY"),
            sa.Column("max_lot_size", sa.Float(), nullable=False, server_default="0.01"),
            sa.Column("risk_per_trade_pct", sa.Float(), nullable=False, server_default="0.5"),
            sa.Column("max_daily_loss_pct", sa.Float(), nullable=False, server_default="2.0"),
            sa.Column("max_open_positions", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("allowed_instruments_json", sa.Text(), nullable=False, server_default='["EURUSD","GBPUSD"]'),
            sa.Column("consent_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("consented_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("mt5_account_id", name="uq_account_trading_authorizations_mt5_account_id"),
        )
    indexes = {idx["name"] for idx in insp.get_indexes("account_trading_authorizations")} if "account_trading_authorizations" in set(sa.inspect(bind).get_table_names()) else set()
    if "ix_account_trading_authorizations_user_id" not in indexes:
        op.create_index("ix_account_trading_authorizations_user_id", "account_trading_authorizations", ["user_id"])
    if "ix_account_trading_authorizations_mt5_account_id" not in indexes:
        op.create_index("ix_account_trading_authorizations_mt5_account_id", "account_trading_authorizations", ["mt5_account_id"])


def downgrade() -> None:
    op.drop_index("ix_account_trading_authorizations_mt5_account_id", table_name="account_trading_authorizations")
    op.drop_index("ix_account_trading_authorizations_user_id", table_name="account_trading_authorizations")
    op.drop_table("account_trading_authorizations")
