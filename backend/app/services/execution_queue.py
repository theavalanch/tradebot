from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.domain import ConnectorDevice, ExecutionCommand


def enqueue_execution_command(
    db: Session,
    *,
    user_id: str,
    mt5_account_id: str,
    command_type: str,
    payload: dict[str, Any],
    ttl_seconds: int = 60,
) -> ExecutionCommand:
    """Persist a command. Call only after the relevant approval/risk checks pass."""
    device = db.query(ConnectorDevice).filter(
        ConnectorDevice.user_id == user_id,
        ConnectorDevice.mt5_account_id == mt5_account_id,
        ConnectorDevice.status == "ONLINE",
        ConnectorDevice.last_heartbeat_at.isnot(None),
        ConnectorDevice.last_heartbeat_at >= datetime.now(timezone.utc) - timedelta(seconds=60),
    ).order_by(ConnectorDevice.last_heartbeat_at.desc()).first()
    if not device:
        raise ValueError("No online Acebot connector is available for this MT5 account.")
    now = datetime.now(timezone.utc)
    command = ExecutionCommand(
        user_id=user_id,
        mt5_account_id=mt5_account_id,
        connector_device_id=device.id,
        command_type=command_type,
        payload_json=json.dumps(payload, separators=(",", ":")),
        status="PENDING",
        expires_at=now + timedelta(seconds=max(5, min(ttl_seconds, 300))),
    )
    db.add(command)
    db.flush()
    return command
