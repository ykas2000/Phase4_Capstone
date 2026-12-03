"""Add saga orchestration, outbox, idempotency, probe slot and alert rule tables.

Revision ID: 20261203_0003
Revises: 20261127_0002
"""
from alembic import op
import sqlalchemy as sa


revision = "20261203_0003"
down_revision = "20261127_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("provisioning_status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
    )
    op.create_table(
        "saga_executions",
        sa.Column("saga_id", sa.String(length=36), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("current_step", sa.Integer(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("compensation_stack_json", sa.Text(), nullable=False),
        sa.Column("error_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("saga_id"),
    )
    op.create_index("ix_saga_executions_correlation_id", "saga_executions", ["correlation_id"])
    op.create_table(
        "saga_step_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("saga_id", sa.String(length=36), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("step_name", sa.String(length=50), nullable=False),
        sa.Column("direction", sa.String(length=12), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["saga_id"], ["saga_executions.saga_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_saga_step_logs_saga_id", "saga_step_logs", ["saga_id"])
    op.create_table(
        "saga_dead_letters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("saga_id", sa.String(length=36), nullable=False),
        sa.Column("failed_step_index", sa.Integer(), nullable=False),
        sa.Column("failed_step_name", sa.String(length=50), nullable=False),
        sa.Column("error_type", sa.String(length=100), nullable=False),
        sa.Column("stack_trace", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["saga_id"], ["saga_executions.saga_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_saga_dead_letters_saga_id", "saga_dead_letters", ["saga_id"])
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("aggregate_type", sa.String(length=50), nullable=False),
        sa.Column("aggregate_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("priority", sa.String(length=10), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id"),
    )
    op.create_index("ix_outbox_events_aggregate_id", "outbox_events", ["aggregate_id"])
    op.create_index("ix_outbox_events_correlation_id", "outbox_events", ["correlation_id"])
    op.create_table(
        "saga_idempotency_keys",
        sa.Column("idempotency_key", sa.String(length=150), nullable=False),
        sa.Column("saga_id", sa.String(length=36), nullable=False),
        sa.Column("step_name", sa.String(length=50), nullable=False),
        sa.Column("direction", sa.String(length=12), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("idempotency_key"),
    )
    op.create_index("ix_saga_idempotency_keys_saga_id", "saga_idempotency_keys", ["saga_id"])
    op.create_table(
        "probe_slots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(length=50), nullable=False),
        sa.Column("ip_address", sa.String(length=15), nullable=False),
        sa.Column("worker_id", sa.String(length=30), nullable=False),
        sa.Column("saga_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("reserved_at", sa.DateTime(), nullable=False),
        sa.Column("released_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["device_id"], ["devices.device_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_probe_slots_device_id", "probe_slots", ["device_id"])
    op.create_index("ix_probe_slots_saga_id", "probe_slots", ["saga_id"])
    op.create_table(
        "alert_rules",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(length=50), nullable=False),
        sa.Column("rule_type", sa.String(length=30), nullable=False),
        sa.Column("threshold_seconds", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("saga_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["device_id"], ["devices.device_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alert_rules_device_id", "alert_rules", ["device_id"])
    op.create_index("ix_alert_rules_saga_id", "alert_rules", ["saga_id"])


def downgrade() -> None:
    # Dropping tables removes their indexes (MySQL rejects dropping FK-backing indexes first).
    op.drop_table("alert_rules")
    op.drop_table("probe_slots")
    op.drop_table("saga_idempotency_keys")
    op.drop_table("outbox_events")
    op.drop_table("saga_dead_letters")
    op.drop_table("saga_step_logs")
    op.drop_table("saga_executions")
    op.drop_column("devices", "provisioning_status")
