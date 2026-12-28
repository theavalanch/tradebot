"""Add Acebot Windows connector and durable execution commands.

Revision ID: 002_connector_execution
Revises: 001_initial_schema
"""
from alembic import op
import sqlalchemy as sa

revision = "002_connector_execution"
down_revision = "001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "connector_devices" not in existing_tables:
        op.create_table(
            "connector_devices",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("mt5_account_id", sa.String(36), sa.ForeignKey("mt5_accounts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(100), nullable=False),
            sa.Column("token_hash", sa.String(64), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    cd_indexes = {idx["name"] for idx in insp.get_indexes("connector_devices")} if "connector_devices" in set(sa.inspect(bind).get_table_names()) else set()
    if "ix_connector_devices_user_id" not in cd_indexes:
        op.create_index("ix_connector_devices_user_id", "connector_devices", ["user_id"])
    if "ix_connector_devices_mt5_account_id" not in cd_indexes:
        op.create_index("ix_connector_devices_mt5_account_id", "connector_devices", ["mt5_account_id"])
    if "ix_connector_devices_token_hash" not in cd_indexes:
        op.create_index("ix_connector_devices_token_hash", "connector_devices", ["token_hash"], unique=True)

    if "execution_commands" not in existing_tables:
        op.create_table(
            "execution_commands",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("mt5_account_id", sa.String(36), sa.ForeignKey("mt5_accounts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("connector_device_id", sa.String(36), sa.ForeignKey("connector_devices.id", ondelete="SET NULL"), nullable=True),
            sa.Column("command_type", sa.String(32), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    ec_indexes = {idx["name"] for idx in insp.get_indexes("execution_commands")} if "execution_commands" in set(sa.inspect(bind).get_table_names()) else set()
    if "ix_execution_commands_user_id" not in ec_indexes:
        op.create_index("ix_execution_commands_user_id", "execution_commands", ["user_id"])
    if "ix_execution_commands_mt5_account_id" not in ec_indexes:
        op.create_index("ix_execution_commands_mt5_account_id", "execution_commands", ["mt5_account_id"])
    if "ix_execution_commands_status" not in ec_indexes:
        op.create_index("ix_execution_commands_status", "execution_commands", ["status"])


def downgrade() -> None:
    op.drop_index("ix_execution_commands_status", table_name="execution_commands")
    op.drop_index("ix_execution_commands_mt5_account_id", table_name="execution_commands")
    op.drop_index("ix_execution_commands_user_id", table_name="execution_commands")
    op.drop_table("execution_commands")
    op.drop_index("ix_connector_devices_token_hash", table_name="connector_devices")
    op.drop_index("ix_connector_devices_mt5_account_id", table_name="connector_devices")
    op.drop_index("ix_connector_devices_user_id", table_name="connector_devices")
    op.drop_table("connector_devices")
