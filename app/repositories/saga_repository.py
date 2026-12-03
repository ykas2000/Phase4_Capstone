import json
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Device, utc_now
from app.sagas.models import (
    AlertRule,
    OutboxEvent,
    ProbeSlot,
    ProbeSlotStatus,
    SagaDeadLetter,
    SagaExecution,
    SagaIdempotencyKey,
    SagaStepLog,
)


class SagaRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, saga: SagaExecution) -> SagaExecution:
        self._session.add(saga)
        return saga

    def get(self, saga_id: str) -> SagaExecution | None:
        return self._session.get(SagaExecution, saga_id)

    def update(self, saga_id: str, **fields: Any) -> SagaExecution:
        saga = self._session.get(SagaExecution, saga_id, with_for_update=True)
        if saga is None:
            raise LookupError(f"Saga {saga_id} not found")
        for name, value in fields.items():
            setattr(saga, name, value)
        return saga

    def log_step(
        self, saga_id: str, step_index: int, step_name: str, direction: str,
        status: str, attempt: int = 1, detail: str | None = None,
    ) -> None:
        self._session.add(SagaStepLog(
            saga_id=saga_id, step_index=step_index, step_name=step_name, direction=direction,
            status=status, attempt=attempt, detail=detail,
        ))

    def step_logs(self, saga_id: str) -> list[SagaStepLog]:
        return list(self._session.scalars(
            select(SagaStepLog).where(SagaStepLog.saga_id == saga_id).order_by(SagaStepLog.id)
        ))

    def add_dead_letter(self, dead_letter: SagaDeadLetter) -> None:
        self._session.add(dead_letter)

    def open_dead_letters(self, saga_id: str) -> list[SagaDeadLetter]:
        return list(self._session.scalars(
            select(SagaDeadLetter)
            .where(SagaDeadLetter.saga_id == saga_id, SagaDeadLetter.resolved_at.is_(None))
            .order_by(SagaDeadLetter.id)
        ))


class OutboxRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self, event_type: str, aggregate_id: str, correlation_id: str, payload: dict[str, Any],
        aggregate_type: str = "saga", priority: str = "NORMAL", event_id: str | None = None,
    ) -> OutboxEvent:
        event = OutboxEvent(
            event_id=event_id or str(uuid4()), aggregate_type=aggregate_type,
            aggregate_id=aggregate_id, event_type=event_type, priority=priority,
            correlation_id=correlation_id, payload_json=json.dumps(payload, default=str),
        )
        self._session.add(event)
        return event

    def list_for(self, aggregate_id: str) -> list[OutboxEvent]:
        return list(self._session.scalars(
            select(OutboxEvent).where(OutboxEvent.aggregate_id == aggregate_id).order_by(OutboxEvent.id)
        ))

    def exists(self, event_id: str) -> bool:
        return self._session.scalar(select(OutboxEvent.id).where(OutboxEvent.event_id == event_id)) is not None


class IdempotencyRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, key: str) -> SagaIdempotencyKey | None:
        return self._session.get(SagaIdempotencyKey, key)

    def record(
        self, key: str, saga_id: str, step_name: str, direction: str, status: str,
        result: dict[str, Any],
    ) -> None:
        self._session.add(SagaIdempotencyKey(
            idempotency_key=key, saga_id=saga_id, step_name=step_name, direction=direction,
            status=status, result_json=json.dumps(result, default=str),
        ))


class ProvisioningRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_device(self, device_id: str, for_update: bool = False) -> Device | None:
        return self._session.get(Device, device_id, with_for_update=for_update)

    def add_device(self, device: Device) -> None:
        self._session.add(device)
        self._session.flush()

    def active_slot(self, saga_id: str) -> ProbeSlot | None:
        return self._session.scalars(
            select(ProbeSlot)
            .where(ProbeSlot.saga_id == saga_id, ProbeSlot.status == ProbeSlotStatus.RESERVED.value)
            .with_for_update()
        ).first()

    def worker_loads(self) -> dict[str, int]:
        rows = self._session.execute(
            select(ProbeSlot.worker_id, func.count())
            .where(ProbeSlot.status == ProbeSlotStatus.RESERVED.value)
            .group_by(ProbeSlot.worker_id)
        )
        return {worker_id: count for worker_id, count in rows}

    def add_slot(self, slot: ProbeSlot) -> ProbeSlot:
        self._session.add(slot)
        self._session.flush()
        return slot

    def release_slot(self, slot: ProbeSlot) -> None:
        slot.status = ProbeSlotStatus.RELEASED.value
        slot.released_at = utc_now()

    def enabled_rule(self, saga_id: str) -> AlertRule | None:
        return self._session.scalars(
            select(AlertRule).where(AlertRule.saga_id == saga_id, AlertRule.enabled.is_(True))
            .with_for_update()
        ).first()

    def add_rule(self, rule: AlertRule) -> AlertRule:
        self._session.add(rule)
        self._session.flush()
        return rule
