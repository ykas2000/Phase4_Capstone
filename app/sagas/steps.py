import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Device
from app.repositories.saga_repository import (
    IdempotencyRepository,
    OutboxRepository,
    ProvisioningRepository,
    SagaRepository,
)
from app.sagas.models import (
    AlertRule,
    NodeStatus,
    ProbeSlot,
    ProbeSlotStatus,
    StepDirection,
    StepStatus,
)


logger = logging.getLogger("netpulse.saga")

POLLER_WORKERS = ("poller-1", "poller-2", "poller-3")
SLOTS_PER_WORKER = 100
_DONE_STATUSES = {StepStatus.SUCCEEDED.value, StepStatus.NO_OP_COMPENSATED.value}


def log_event(event: str, **fields: Any) -> None:
    logger.info(json.dumps({"event": event, **fields}, default=str))


class SagaStepError(Exception):
    """A business failure that makes the saga roll back."""


class SagaStepTimeout(SagaStepError):
    """The step outcome is unknown, so its own compensation must also run."""


@dataclass
class SagaContext:
    saga_id: str
    correlation_id: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class StepResult:
    data: dict[str, Any] = field(default_factory=dict)
    no_op: bool = False
    replayed: bool = False


class SagaStep(ABC):
    name: str
    compensation_name: str
    forward_event: str
    compensation_event: str

    @abstractmethod
    def execute(self, session: Session, ctx: SagaContext) -> StepResult: ...

    @abstractmethod
    def compensate(self, session: Session, ctx: SagaContext) -> StepResult: ...


class RegisterNodeStep(SagaStep):
    name = "register_node"
    compensation_name = "deactivate_node"
    forward_event = "NodeRegistered"
    compensation_event = "NodeDeactivated"

    def execute(self, session: Session, ctx: SagaContext) -> StepResult:
        repository = ProvisioningRepository(session)
        payload = ctx.payload
        if repository.get_device(payload["device_id"]) is not None:
            raise SagaStepError(f"Device {payload['device_id']} already exists")
        repository.add_device(Device(
            device_id=payload["device_id"], name=payload["name"],
            device_type=payload["device_type"], ip_address=payload["ip_address"],
            status=payload.get("status", "online"), location=payload.get("location"),
            provisioning_status=NodeStatus.PROVISIONING.value,
        ))
        return StepResult({"device_id": payload["device_id"], "provisioning_status": NodeStatus.PROVISIONING.value})

    def compensate(self, session: Session, ctx: SagaContext) -> StepResult:
        device = ProvisioningRepository(session).get_device(ctx.payload["device_id"], for_update=True)
        # Only nodes still in flight belong to this saga; never touch an ACTIVE device.
        if device is None or device.provisioning_status != NodeStatus.PROVISIONING.value:
            return StepResult({"device_id": ctx.payload["device_id"]}, no_op=True)
        device.provisioning_status = NodeStatus.DEPROVISIONED.value
        return StepResult({"device_id": device.device_id, "provisioning_status": device.provisioning_status})


class AssignProbeSlotStep(SagaStep):
    name = "assign_probe_slot"
    compensation_name = "release_probe_slot"
    forward_event = "ProbeSlotAssigned"
    compensation_event = "ProbeSlotReleased"

    def execute(self, session: Session, ctx: SagaContext) -> StepResult:
        repository = ProvisioningRepository(session)
        existing = repository.active_slot(ctx.saga_id)
        if existing is not None:
            return StepResult({"slot_id": existing.id, "worker_id": existing.worker_id})
        loads = repository.worker_loads()
        worker_id = min(POLLER_WORKERS, key=lambda worker: loads.get(worker, 0))
        if loads.get(worker_id, 0) >= SLOTS_PER_WORKER:
            raise SagaStepError("No polling worker capacity available")
        slot = repository.add_slot(ProbeSlot(
            device_id=ctx.payload["device_id"], ip_address=ctx.payload["ip_address"],
            worker_id=worker_id, saga_id=ctx.saga_id, status=ProbeSlotStatus.RESERVED.value,
        ))
        return StepResult({"slot_id": slot.id, "worker_id": worker_id, "ip_address": slot.ip_address})

    def compensate(self, session: Session, ctx: SagaContext) -> StepResult:
        repository = ProvisioningRepository(session)
        slot = repository.active_slot(ctx.saga_id)
        if slot is None:
            return StepResult({"reason": "no active probe slot reservation"}, no_op=True)
        repository.release_slot(slot)
        return StepResult({"slot_id": slot.id, "worker_id": slot.worker_id})


class EnableAlertRuleStep(SagaStep):
    name = "enable_alert_rule"
    compensation_name = "disable_alert_rule"
    forward_event = "AlertRuleEnabled"
    compensation_event = "AlertRuleDisabled"

    def execute(self, session: Session, ctx: SagaContext) -> StepResult:
        rule = ProvisioningRepository(session).add_rule(AlertRule(
            device_id=ctx.payload["device_id"], rule_type="OFFLINE_THRESHOLD",
            threshold_seconds=ctx.payload.get("offline_threshold_seconds", 300),
            enabled=True, saga_id=ctx.saga_id,
        ))
        return StepResult({"rule_id": rule.id, "threshold_seconds": rule.threshold_seconds})

    def compensate(self, session: Session, ctx: SagaContext) -> StepResult:
        rule = ProvisioningRepository(session).enabled_rule(ctx.saga_id)
        if rule is None:
            return StepResult({"reason": "no enabled alert rule"}, no_op=True)
        rule.enabled = False
        return StepResult({"rule_id": rule.id})


def default_onboarding_steps() -> list[SagaStep]:
    return [RegisterNodeStep(), AssignProbeSlotStep(), EnableAlertRuleStep()]


class IdempotentStepExecutor:
    """Runs one step direction in its own transaction, guarded by an idempotency key and outbox write."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def idempotency_key(saga_id: str, step_name: str, direction: StepDirection) -> str:
        return f"{saga_id}:{step_name}:{direction.value}"

    def run(
        self, step: SagaStep, direction: StepDirection, ctx: SagaContext,
        step_index: int, attempt: int = 1,
    ) -> StepResult:
        forward = direction is StepDirection.FORWARD
        step_name = step.name if forward else step.compensation_name
        key = self.idempotency_key(ctx.saga_id, step.name, direction)
        log_fields = {
            "saga_id": ctx.saga_id, "correlation_id": ctx.correlation_id,
            "step": step_name, "direction": direction.value, "attempt": attempt,
        }
        try:
            with self._session_factory.begin() as session:
                cached = self._cached(session, key)
                if cached is not None:
                    log_event("saga.step.replayed", **log_fields)
                    return cached
                result = step.execute(session, ctx) if forward else step.compensate(session, ctx)
                status = StepStatus.NO_OP_COMPENSATED if result.no_op else StepStatus.SUCCEEDED
                IdempotencyRepository(session).record(
                    key, ctx.saga_id, step.name, direction.value, status.value, result.data
                )
                if not result.no_op:
                    OutboxRepository(session).add(
                        step.forward_event if forward else step.compensation_event,
                        aggregate_id=ctx.saga_id, correlation_id=ctx.correlation_id,
                        payload={
                            "saga_event": "StepCompleted" if forward else "StepCompensated",
                            "step_name": step_name, "idempotency_key": key, **result.data,
                        },
                    )
                SagaRepository(session).log_step(
                    ctx.saga_id, step_index, step_name, direction.value, status.value, attempt,
                    json.dumps(result.data, default=str),
                )
        except IntegrityError:
            # A concurrent duplicate delivery committed the same key first.
            with self._session_factory() as session:
                cached = self._cached(session, key)
            if cached is None:
                self._log_failure(ctx, step_index, step_name, direction, attempt, "IntegrityError")
                raise
            log_event("saga.step.replayed", **log_fields)
            return cached
        except Exception as error:
            self._log_failure(ctx, step_index, step_name, direction, attempt, repr(error))
            log_event("saga.step.failed", error=repr(error), **log_fields)
            raise
        log_event("saga.step." + ("no_op" if result.no_op else "succeeded"), **log_fields)
        return result

    @staticmethod
    def _cached(session: Session, key: str) -> StepResult | None:
        record = IdempotencyRepository(session).get(key)
        if record is None or record.status not in _DONE_STATUSES:
            return None
        return StepResult(
            json.loads(record.result_json),
            no_op=record.status == StepStatus.NO_OP_COMPENSATED.value, replayed=True,
        )

    def _log_failure(
        self, ctx: SagaContext, step_index: int, step_name: str, direction: StepDirection,
        attempt: int, detail: str,
    ) -> None:
        with self._session_factory.begin() as session:
            SagaRepository(session).log_step(
                ctx.saga_id, step_index, step_name, direction.value, StepStatus.FAILED.value,
                attempt, detail,
            )
