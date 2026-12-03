import json
import random
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from app.db.models import utc_now
from app.repositories.saga_repository import OutboxRepository, ProvisioningRepository, SagaRepository
from app.sagas.models import (
    NodeStatus,
    OnboardingRequest,
    SagaDeadLetter,
    SagaExecution,
    SagaStatus,
    StepDirection,
)
from app.sagas.steps import (
    IdempotentStepExecutor,
    SagaContext,
    SagaStep,
    SagaStepTimeout,
    default_onboarding_steps,
    log_event,
)


class SagaNotRecoverableError(Exception):
    pass


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 0.2
    max_delay: float = 2.0

    def delay(self, attempt: int) -> float:
        cap = min(self.max_delay, self.base_delay * 2 ** (attempt - 1))
        return random.uniform(cap / 2, cap)


@dataclass(frozen=True)
class SagaResult:
    saga_id: str
    correlation_id: str
    status: SagaStatus
    error_reason: str | None = None


class TargetOnboardingSaga:
    workflow_type = "TARGET_ONBOARDING"

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        steps: Sequence[SagaStep] | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._session_factory = session_factory
        self._steps = list(steps) if steps is not None else default_onboarding_steps()
        self._retry_policy = retry_policy or RetryPolicy()
        self._sleep = sleep
        self._executor = IdempotentStepExecutor(session_factory)

    def start(self, request: OnboardingRequest | dict[str, Any], correlation_id: str | None = None) -> SagaResult:
        payload = OnboardingRequest.model_validate(request).model_dump(mode="json")
        ctx = SagaContext(saga_id=str(uuid4()), correlation_id=correlation_id or str(uuid4()), payload=payload)
        with self._session_factory.begin() as session:
            SagaRepository(session).create(SagaExecution(
                saga_id=ctx.saga_id, correlation_id=ctx.correlation_id,
                workflow_type=self.workflow_type, status=SagaStatus.PENDING.value,
                payload_json=json.dumps(payload),
            ))
        log_event("saga.started", saga_id=ctx.saga_id, correlation_id=ctx.correlation_id,
                  workflow_type=self.workflow_type, device_id=payload["device_id"])
        self._transition(ctx, SagaStatus.RUNNING)
        return self._run_forward(ctx)

    def resume_failed_compensation(self, saga_id: str) -> SagaResult:
        with self._session_factory() as session:
            saga = SagaRepository(session).get(saga_id)
            if saga is None:
                raise LookupError(f"Saga {saga_id} not found")
            if saga.status != SagaStatus.COMPENSATION_FAILED.value:
                raise SagaNotRecoverableError(f"Saga {saga_id} is {saga.status}, not COMPENSATION_FAILED")
            ctx = SagaContext(saga_id, saga.correlation_id, json.loads(saga.payload_json))
            stack = json.loads(saga.compensation_stack_json)
        log_event("saga.compensation.resumed", saga_id=saga_id, correlation_id=ctx.correlation_id,
                  remaining_steps=[self._steps[index].compensation_name for index in reversed(stack)])
        self._transition(ctx, SagaStatus.COMPENSATING)
        return self._compensate(ctx, stack)

    def get(self, saga_id: str) -> SagaResult:
        with self._session_factory() as session:
            saga = SagaRepository(session).get(saga_id)
            if saga is None:
                raise LookupError(f"Saga {saga_id} not found")
            return SagaResult(saga.saga_id, saga.correlation_id, SagaStatus(saga.status), saga.error_reason)

    def _run_forward(self, ctx: SagaContext) -> SagaResult:
        stack: list[int] = []
        for index, step in enumerate(self._steps):
            self._transition(ctx, SagaStatus.RUNNING, current_step=index)
            try:
                self._executor.run(step, StepDirection.FORWARD, ctx, index)
            except Exception as error:
                if isinstance(error, SagaStepTimeout):
                    stack.append(index)
                reason = f"{step.name} failed: {error!r}"
                self._transition(ctx, SagaStatus.COMPENSATING, error_reason=reason,
                                 compensation_stack_json=json.dumps(stack))
                return self._compensate(ctx, stack)
            stack.append(index)
            self._transition(ctx, SagaStatus.RUNNING, compensation_stack_json=json.dumps(stack))
        return self._complete(ctx)

    def _complete(self, ctx: SagaContext) -> SagaResult:
        with self._session_factory.begin() as session:
            device = ProvisioningRepository(session).get_device(ctx.payload["device_id"], for_update=True)
            device.provisioning_status = NodeStatus.ACTIVE.value
            SagaRepository(session).update(
                ctx.saga_id, status=SagaStatus.COMPLETED.value, current_step=len(self._steps)
            )
            OutboxRepository(session).add(
                "TargetOnboarded", aggregate_id=ctx.saga_id, correlation_id=ctx.correlation_id,
                payload={"device_id": device.device_id, "ip_address": device.ip_address},
            )
        log_event("saga.completed", saga_id=ctx.saga_id, correlation_id=ctx.correlation_id)
        return self.get(ctx.saga_id)

    def _compensate(self, ctx: SagaContext, stack: list[int]) -> SagaResult:
        stack = list(stack)
        while stack:
            index = stack[-1]
            step = self._steps[index]
            try:
                self._compensate_with_retry(step, ctx, index)
            except Exception as error:
                return self._dead_letter(ctx, stack, index, error)
            stack.pop()
            self._transition(ctx, SagaStatus.COMPENSATING, compensation_stack_json=json.dumps(stack))
        with self._session_factory.begin() as session:
            SagaRepository(session).update(ctx.saga_id, status=SagaStatus.ROLLED_BACK.value)
            for dead_letter in SagaRepository(session).open_dead_letters(ctx.saga_id):
                dead_letter.resolved_at = utc_now()
        log_event("saga.rolled_back", saga_id=ctx.saga_id, correlation_id=ctx.correlation_id)
        return self.get(ctx.saga_id)

    def _compensate_with_retry(self, step: SagaStep, ctx: SagaContext, index: int) -> None:
        for attempt in range(1, self._retry_policy.max_attempts + 1):
            try:
                self._executor.run(step, StepDirection.COMPENSATE, ctx, index, attempt)
                return
            except Exception:
                if attempt == self._retry_policy.max_attempts:
                    raise
                delay = self._retry_policy.delay(attempt)
                log_event("saga.compensation.retry", saga_id=ctx.saga_id, correlation_id=ctx.correlation_id,
                          step=step.compensation_name, attempt=attempt, next_delay_seconds=round(delay, 3))
                self._sleep(delay)

    def _dead_letter(self, ctx: SagaContext, stack: list[int], index: int, error: Exception) -> SagaResult:
        step = self._steps[index]
        reason = f"{step.compensation_name} failed after {self._retry_policy.max_attempts} attempts: {error!r}"
        with self._session_factory.begin() as session:
            repository = SagaRepository(session)
            repository.update(
                ctx.saga_id, status=SagaStatus.COMPENSATION_FAILED.value, error_reason=reason,
                compensation_stack_json=json.dumps(stack),
            )
            repository.add_dead_letter(SagaDeadLetter(
                saga_id=ctx.saga_id, failed_step_index=index, failed_step_name=step.compensation_name,
                error_type=type(error).__name__,
                stack_trace="".join(traceback.format_exception(error)),
                payload_json=json.dumps(ctx.payload),
            ))
            OutboxRepository(session).add(
                "SagaInterventionRequired", aggregate_id=ctx.saga_id, correlation_id=ctx.correlation_id,
                priority="HIGH",
                payload={"failed_step_index": index, "failed_step": step.compensation_name, "reason": reason},
            )
        log_event("saga.compensation_failed", saga_id=ctx.saga_id, correlation_id=ctx.correlation_id,
                  failed_step=step.compensation_name, error=repr(error))
        return self.get(ctx.saga_id)

    def _transition(self, ctx: SagaContext, status: SagaStatus, **fields: Any) -> None:
        with self._session_factory.begin() as session:
            SagaRepository(session).update(ctx.saga_id, status=status.value, **fields)
