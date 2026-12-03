import json
import threading

from sqlalchemy import select

from app.repositories.saga_repository import OutboxRepository, SagaRepository
from app.sagas.fault_injection import FaultInjectingStep
from app.sagas.models import (
    NodeStatus,
    ProbeSlot,
    ProbeSlotStatus,
    SagaExecution,
    SagaIdempotencyKey,
    SagaStatus,
    StepDirection,
    StepStatus,
)
from app.sagas.orchestrator import RetryPolicy, TargetOnboardingSaga
from app.sagas.steps import (
    AssignProbeSlotStep,
    EnableAlertRuleStep,
    IdempotentStepExecutor,
    RegisterNodeStep,
    SagaContext,
    SagaStepTimeout,
)
from app.db.models import Device


def _prepare(session_factory, payload, saga_id: str = "saga-idem-1") -> SagaContext:
    ctx = SagaContext(saga_id=saga_id, correlation_id="corr-idem", payload=payload)
    with session_factory.begin() as session:
        session.add(SagaExecution(
            saga_id=saga_id, correlation_id=ctx.correlation_id, workflow_type="TARGET_ONBOARDING",
            status=SagaStatus.RUNNING.value, payload_json=json.dumps(payload),
        ))
    IdempotentStepExecutor(session_factory).run(RegisterNodeStep(), StepDirection.FORWARD, ctx, 0)
    return ctx


def test_idempotency_key_format() -> None:
    key = IdempotentStepExecutor.idempotency_key("9f8a", "assign_probe_slot", StepDirection.FORWARD)

    assert key == "9f8a:assign_probe_slot:FORWARD"


def test_duplicate_assign_probe_slot_allocates_exactly_one_slot(session_factory, payload) -> None:
    ctx = _prepare(session_factory, payload)
    executor = IdempotentStepExecutor(session_factory)

    first = executor.run(AssignProbeSlotStep(), StepDirection.FORWARD, ctx, 1)
    second = executor.run(AssignProbeSlotStep(), StepDirection.FORWARD, ctx, 1)

    assert not first.replayed and second.replayed
    assert second.data == first.data
    with session_factory() as session:
        assert len(session.scalars(select(ProbeSlot)).all()) == 1
        events = [e.event_type for e in OutboxRepository(session).list_for(ctx.saga_id)]
        key = session.get(SagaIdempotencyKey, f"{ctx.saga_id}:assign_probe_slot:FORWARD")
    assert events.count("ProbeSlotAssigned") == 1
    assert key.status == StepStatus.SUCCEEDED.value


def test_outbox_event_is_written_in_same_commit_as_state(session_factory, payload) -> None:
    ctx = _prepare(session_factory, payload)
    IdempotentStepExecutor(session_factory).run(AssignProbeSlotStep(), StepDirection.FORWARD, ctx, 1)

    with session_factory() as session:
        event = [e for e in OutboxRepository(session).list_for(ctx.saga_id) if e.event_type == "ProbeSlotAssigned"][0]
        slot = session.scalars(select(ProbeSlot)).one()
    body = json.loads(event.payload_json)
    assert body["saga_event"] == "StepCompleted"
    assert body["slot_id"] == slot.id
    assert body["idempotency_key"] == f"{ctx.saga_id}:assign_probe_slot:FORWARD"
    assert event.correlation_id == "corr-idem"


def test_failed_step_leaves_no_state_no_key_and_no_outbox_row(session_factory, payload) -> None:
    ctx = _prepare(session_factory, payload)
    failing = FaultInjectingStep(AssignProbeSlotStep(), forward_failures=1)

    try:
        IdempotentStepExecutor(session_factory).run(failing, StepDirection.FORWARD, ctx, 1)
    except Exception:
        pass

    with session_factory() as session:
        assert session.scalars(select(ProbeSlot)).all() == []
        assert session.get(SagaIdempotencyKey, f"{ctx.saga_id}:assign_probe_slot:FORWARD") is None
        assert "ProbeSlotAssigned" not in [e.event_type for e in OutboxRepository(session).list_for(ctx.saga_id)]


def test_compensating_unexecuted_step_is_a_clean_no_op(session_factory, payload) -> None:
    ctx = _prepare(session_factory, payload)
    executor = IdempotentStepExecutor(session_factory)

    result = executor.run(AssignProbeSlotStep(), StepDirection.COMPENSATE, ctx, 1)
    replay = executor.run(AssignProbeSlotStep(), StepDirection.COMPENSATE, ctx, 1)

    assert result.no_op and replay.no_op and replay.replayed
    with session_factory() as session:
        logs = [(l.step_name, l.status) for l in SagaRepository(session).step_logs(ctx.saga_id)]
        events = [e.event_type for e in OutboxRepository(session).list_for(ctx.saga_id)]
    assert ("release_probe_slot", StepStatus.NO_OP_COMPENSATED.value) in logs
    assert "ProbeSlotReleased" not in events


def test_duplicate_compensation_releases_once(session_factory, payload) -> None:
    ctx = _prepare(session_factory, payload)
    executor = IdempotentStepExecutor(session_factory)
    executor.run(AssignProbeSlotStep(), StepDirection.FORWARD, ctx, 1)

    executor.run(AssignProbeSlotStep(), StepDirection.COMPENSATE, ctx, 1)
    executor.run(AssignProbeSlotStep(), StepDirection.COMPENSATE, ctx, 1)

    with session_factory() as session:
        events = [e.event_type for e in OutboxRepository(session).list_for(ctx.saga_id)]
        assert session.scalars(select(ProbeSlot)).one().status == ProbeSlotStatus.RELEASED.value
    assert events.count("ProbeSlotReleased") == 1


def test_concurrent_duplicate_deliveries_allocate_one_slot(session_factory, payload) -> None:
    ctx = _prepare(session_factory, payload)
    executor = IdempotentStepExecutor(session_factory)
    results, errors = [], []

    def deliver() -> None:
        try:
            results.append(executor.run(AssignProbeSlotStep(), StepDirection.FORWARD, ctx, 1))
        except Exception as error:  # surfaced via the assertion below
            errors.append(error)

    threads = [threading.Thread(target=deliver) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    with session_factory() as session:
        slots = session.scalars(select(ProbeSlot)).all()
        events = [e.event_type for e in OutboxRepository(session).list_for(ctx.saga_id)]
    assert len(slots) == 1
    assert events.count("ProbeSlotAssigned") == 1
    assert len(results) + len(errors) == 4 and results


def test_timeout_before_reservation_compensates_as_no_op_then_rolls_back(session_factory, payload) -> None:
    timed_out = FaultInjectingStep(AssignProbeSlotStep(), forward_failures=1, forward_error=SagaStepTimeout)
    saga = TargetOnboardingSaga(
        session_factory, steps=[RegisterNodeStep(), timed_out, EnableAlertRuleStep()],
        retry_policy=RetryPolicy(base_delay=0, max_delay=0), sleep=lambda _d: None,
    )

    result = saga.start(payload)

    assert result.status is SagaStatus.ROLLED_BACK
    with session_factory() as session:
        logs = [(l.step_name, l.direction, l.status) for l in SagaRepository(session).step_logs(result.saga_id)]
        assert session.get(Device, payload["device_id"]).provisioning_status == NodeStatus.DEPROVISIONED.value
    assert logs[-2:] == [
        ("release_probe_slot", "COMPENSATE", StepStatus.NO_OP_COMPENSATED.value),
        ("deactivate_node", "COMPENSATE", StepStatus.SUCCEEDED.value),
    ]
