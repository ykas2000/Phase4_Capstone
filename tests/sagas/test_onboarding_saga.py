import json

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Device
from app.repositories.saga_repository import OutboxRepository, SagaRepository
from app.sagas.fault_injection import FaultInjectingStep
from app.sagas.models import (
    AlertRule,
    NodeStatus,
    ProbeSlot,
    ProbeSlotStatus,
    SagaDeadLetter,
    SagaStatus,
)
from app.sagas.orchestrator import RetryPolicy, TargetOnboardingSaga
from app.sagas.steps import (
    AssignProbeSlotStep,
    EnableAlertRuleStep,
    RegisterNodeStep,
    SagaContext,
    StepResult,
)


NO_SLEEP = RetryPolicy(max_attempts=3, base_delay=0, max_delay=0)


def _saga(factory: sessionmaker[Session], steps=None, sleeps: list[float] | None = None) -> TargetOnboardingSaga:
    sleep = sleeps.append if sleeps is not None else (lambda _delay: None)
    return TargetOnboardingSaga(factory, steps=steps, retry_policy=NO_SLEEP, sleep=sleep)


def _logs(factory, saga_id: str) -> list[tuple[str, str, str]]:
    with factory() as session:
        return [(log.step_name, log.direction, log.status) for log in SagaRepository(session).step_logs(saga_id)]


def _event_types(factory, saga_id: str) -> list[str]:
    with factory() as session:
        return [event.event_type for event in OutboxRepository(session).list_for(saga_id)]


# ---------- Lab 1: orchestration happy path and LIFO rollback ----------

def test_happy_path_completes_and_activates_node(session_factory, payload) -> None:
    result = _saga(session_factory).start(payload, correlation_id="corr-happy")

    assert result.status is SagaStatus.COMPLETED
    assert result.correlation_id == "corr-happy"
    with session_factory() as session:
        device = session.get(Device, payload["device_id"])
        slot = session.scalars(select(ProbeSlot)).one()
        rule = session.scalars(select(AlertRule)).one()
        saga = SagaRepository(session).get(result.saga_id)
    assert device.provisioning_status == NodeStatus.ACTIVE.value
    assert slot.status == ProbeSlotStatus.RESERVED.value and slot.ip_address == payload["ip_address"]
    assert rule.enabled and rule.threshold_seconds == 120
    assert saga.current_step == 3 and json.loads(saga.compensation_stack_json) == [0, 1, 2]
    assert _logs(session_factory, result.saga_id) == [
        ("register_node", "FORWARD", "SUCCEEDED"),
        ("assign_probe_slot", "FORWARD", "SUCCEEDED"),
        ("enable_alert_rule", "FORWARD", "SUCCEEDED"),
    ]
    assert _event_types(session_factory, result.saga_id) == [
        "NodeRegistered", "ProbeSlotAssigned", "AlertRuleEnabled", "TargetOnboarded",
    ]


def test_step3_failure_rolls_back_in_lifo_order(session_factory, payload) -> None:
    failing_alert = FaultInjectingStep(EnableAlertRuleStep(), forward_failures=1)
    steps = [RegisterNodeStep(), AssignProbeSlotStep(), failing_alert]

    result = _saga(session_factory, steps).start(payload)

    assert result.status is SagaStatus.ROLLED_BACK
    assert "enable_alert_rule failed" in result.error_reason
    with session_factory() as session:
        device = session.get(Device, payload["device_id"])
        slot = session.scalars(select(ProbeSlot)).one()
        assert session.scalars(select(AlertRule)).all() == []
    # Semantic undo: the node row (audit history) is kept, only marked DEPROVISIONED.
    assert device is not None and device.provisioning_status == NodeStatus.DEPROVISIONED.value
    assert slot.status == ProbeSlotStatus.RELEASED.value and slot.released_at is not None
    assert failing_alert.compensate_calls == 0
    assert _logs(session_factory, result.saga_id) == [
        ("register_node", "FORWARD", "SUCCEEDED"),
        ("assign_probe_slot", "FORWARD", "SUCCEEDED"),
        ("enable_alert_rule", "FORWARD", "FAILED"),
        ("release_probe_slot", "COMPENSATE", "SUCCEEDED"),
        ("deactivate_node", "COMPENSATE", "SUCCEEDED"),
    ]


def test_each_forward_step_commits_before_the_next_starts(session_factory, payload) -> None:
    seen_by_other_connection: list[str | None] = []

    class ObservingStep(AssignProbeSlotStep):
        def execute(self, session: Session, ctx: SagaContext) -> StepResult:
            with session_factory() as other:
                device = other.get(Device, ctx.payload["device_id"])
                seen_by_other_connection.append(device.provisioning_status if device else None)
            return super().execute(session, ctx)

    _saga(session_factory, [RegisterNodeStep(), ObservingStep(), EnableAlertRuleStep()]).start(payload)

    assert seen_by_other_connection == [NodeStatus.PROVISIONING.value]


def test_duplicate_device_fails_without_touching_existing_node(session_factory, payload) -> None:
    assert _saga(session_factory).start(payload).status is SagaStatus.COMPLETED

    second = _saga(session_factory).start(payload)

    assert second.status is SagaStatus.ROLLED_BACK
    with session_factory() as session:
        assert session.get(Device, payload["device_id"]).provisioning_status == NodeStatus.ACTIVE.value


# ---------- Lab 4: compensation retries, dead letter, operator recovery ----------

def test_transient_compensation_failure_recovers_on_third_attempt(session_factory, payload) -> None:
    flaky_release = FaultInjectingStep(AssignProbeSlotStep(), compensate_failures=2)
    steps = [RegisterNodeStep(), flaky_release, FaultInjectingStep(EnableAlertRuleStep(), forward_failures=1)]
    sleeps: list[float] = []

    result = _saga(session_factory, steps, sleeps).start(payload)

    assert result.status is SagaStatus.ROLLED_BACK
    assert flaky_release.compensate_calls == 3
    assert len(sleeps) == 2
    compensation_logs = [log for log in _logs(session_factory, result.saga_id) if log[1] == "COMPENSATE"]
    assert compensation_logs == [
        ("release_probe_slot", "COMPENSATE", "FAILED"),
        ("release_probe_slot", "COMPENSATE", "FAILED"),
        ("release_probe_slot", "COMPENSATE", "SUCCEEDED"),
        ("deactivate_node", "COMPENSATE", "SUCCEEDED"),
    ]
    with session_factory() as session:
        assert session.scalars(select(SagaDeadLetter)).all() == []


def test_persistent_compensation_failure_dead_letters_then_resumes(session_factory, payload) -> None:
    broken_release = FaultInjectingStep(AssignProbeSlotStep(), compensate_failures=99)
    steps = [RegisterNodeStep(), broken_release, FaultInjectingStep(EnableAlertRuleStep(), forward_failures=1)]
    saga = _saga(session_factory, steps)

    failed = saga.start(payload)

    assert failed.status is SagaStatus.COMPENSATION_FAILED
    assert broken_release.compensate_calls == 3
    with session_factory() as session:
        dead_letter = session.scalars(select(SagaDeadLetter)).one()
        node = session.get(Device, payload["device_id"])
        execution = SagaRepository(session).get(failed.saga_id)
        intervention = [e for e in OutboxRepository(session).list_for(failed.saga_id)
                        if e.event_type == "SagaInterventionRequired"]
    assert dead_letter.failed_step_index == 1 and dead_letter.failed_step_name == "release_probe_slot"
    assert "OperationalError" in dead_letter.stack_trace and dead_letter.resolved_at is None
    assert json.loads(dead_letter.payload_json)["device_id"] == payload["device_id"]
    assert json.loads(execution.compensation_stack_json) == [0, 1]
    assert len(intervention) == 1 and intervention[0].priority == "HIGH"
    # Step 1 was never compensated because rollback stopped at the failed step.
    assert node.provisioning_status == NodeStatus.PROVISIONING.value

    broken_release.heal()
    recovered = saga.resume_failed_compensation(failed.saga_id)

    assert recovered.status is SagaStatus.ROLLED_BACK
    with session_factory() as session:
        assert session.get(Device, payload["device_id"]).provisioning_status == NodeStatus.DEPROVISIONED.value
        assert session.scalars(select(ProbeSlot)).one().status == ProbeSlotStatus.RELEASED.value
        assert session.scalars(select(SagaDeadLetter)).one().resolved_at is not None


def test_retry_policy_backoff_is_bounded_and_exponential() -> None:
    policy = RetryPolicy(max_attempts=3, base_delay=0.2, max_delay=0.5)

    for _ in range(50):
        assert 0.1 <= policy.delay(1) <= 0.2
        assert 0.2 <= policy.delay(2) <= 0.4
        assert 0.25 <= policy.delay(3) <= 0.5
