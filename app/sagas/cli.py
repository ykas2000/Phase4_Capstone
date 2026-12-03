"""Operator CLI for NetPulse sagas.

    python -m app.sagas.cli demo [--report Saga/saga_report.html] [-v]
    python -m app.sagas.cli status <saga_id>
    python -m app.sagas.cli resume <saga_id>
"""
import argparse
import html
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

import app.sagas.models  # noqa: F401  registers saga tables
from app.db.models import Device
from app.db.session import SessionLocal
from app.repositories.saga_repository import OutboxRepository, SagaRepository
from app.sagas.choreography import (
    IncidentService,
    InMemoryEventBus,
    NotificationService,
    OutboxEventBus,
    ProbeMarkedOffline,
)
from app.sagas.fault_injection import FaultInjectingStep
from app.sagas.models import ProbeSlot, SagaDeadLetter, SagaStatus, StepDirection
from app.sagas.orchestrator import RetryPolicy, SagaNotRecoverableError, TargetOnboardingSaga
from app.sagas.steps import (
    AssignProbeSlotStep,
    EnableAlertRuleStep,
    IdempotentStepExecutor,
    RegisterNodeStep,
    SagaContext,
    SagaStepTimeout,
)


@dataclass
class Scenario:
    lab: str
    title: str
    expected: str
    passed: bool = True
    facts: list[tuple[str, str]] = field(default_factory=list)
    timeline: list[tuple[str, str, str, int]] = field(default_factory=list)
    events: list[str] = field(default_factory=list)

    def check(self, label: str, condition: bool, value: object) -> None:
        self.passed &= bool(condition)
        self.facts.append((("PASS " if condition else "FAIL ") + label, str(value)))


def _payload(prefix: str) -> dict:
    suffix = uuid4().hex[:6].upper()
    return {
        "device_id": f"{prefix}-{suffix}", "name": f"{prefix} target {suffix}", "device_type": "router",
        "ip_address": f"10.{int(suffix[:2], 16)}.{int(suffix[2:4], 16)}.{int(suffix[4:], 16) or 1}",
        "location": "DC-LAB", "offline_threshold_seconds": 180,
    }


def _collect(factory: sessionmaker[Session], scenario: Scenario, saga_id: str) -> None:
    with factory() as session:
        scenario.timeline = [
            (log.step_name, log.direction, log.status, log.attempt)
            for log in SagaRepository(session).step_logs(saga_id)
        ]
        scenario.events = [
            f"{e.event_type}{' [HIGH]' if e.priority == 'HIGH' else ''}"
            for e in OutboxRepository(session).list_for(saga_id)
        ]


def _device(factory, device_id: str) -> Device:
    with factory() as session:
        return session.get(Device, device_id)


def _slot_states(factory, saga_id: str) -> list[str]:
    with factory() as session:
        return [s.status for s in session.scalars(select(ProbeSlot).where(ProbeSlot.saga_id == saga_id))]


def _quick_saga(factory, steps=None) -> TargetOnboardingSaga:
    return TargetOnboardingSaga(factory, steps=steps, retry_policy=RetryPolicy(base_delay=0.05, max_delay=0.2))


def lab1_happy(factory) -> Scenario:
    s = Scenario("Lab 1", "Orchestrated onboarding - happy path",
                 "COMPLETED, node ACTIVE, probe slot RESERVED, alert rule enabled")
    payload = _payload("RTR")
    result = _quick_saga(factory).start(payload)
    s.check("saga status", result.status is SagaStatus.COMPLETED, result.status.value)
    s.check("node provisioning_status", _device(factory, payload["device_id"]).provisioning_status == "ACTIVE",
            _device(factory, payload["device_id"]).provisioning_status)
    s.check("probe slot", _slot_states(factory, result.saga_id) == ["RESERVED"], _slot_states(factory, result.saga_id))
    s.facts.insert(0, ("saga_id / correlation_id", f"{result.saga_id} / {result.correlation_id}"))
    _collect(factory, s, result.saga_id)
    return s


def lab1_rollback(factory) -> Scenario:
    s = Scenario("Lab 1", "Step 3 fails - LIFO compensation",
                 "ROLLED_BACK, release_probe_slot then deactivate_node, node kept as DEPROVISIONED")
    payload = _payload("SW")
    steps = [RegisterNodeStep(), AssignProbeSlotStep(), FaultInjectingStep(EnableAlertRuleStep(), forward_failures=1)]
    result = _quick_saga(factory, steps).start(payload)
    s.check("saga status", result.status is SagaStatus.ROLLED_BACK, result.status.value)
    s.check("node provisioning_status", _device(factory, payload["device_id"]).provisioning_status == "DEPROVISIONED",
            _device(factory, payload["device_id"]).provisioning_status)
    s.check("probe slot", _slot_states(factory, result.saga_id) == ["RELEASED"], _slot_states(factory, result.saga_id))
    s.facts.insert(0, ("error_reason", result.error_reason))
    _collect(factory, s, result.saga_id)
    order = [name for name, direction, _, _ in s.timeline if direction == "COMPENSATE"]
    s.check("LIFO order", order == ["release_probe_slot", "deactivate_node"], order)
    return s


def lab2_idempotency(factory) -> Scenario:
    s = Scenario("Lab 2", "Duplicate delivery + timeout no-op compensation",
                 "1 slot + 1 ProbeSlotAssigned for duplicate calls; timed-out step compensates as NO_OP")
    saga = _quick_saga(factory)
    result = saga.start(_payload("SRV"))
    with factory() as session:
        payload = json.loads(SagaRepository(session).get(result.saga_id).payload_json)
    ctx = SagaContext(result.saga_id, result.correlation_id, payload)
    replay = IdempotentStepExecutor(factory).run(AssignProbeSlotStep(), StepDirection.FORWARD, ctx, 1)
    with factory() as session:
        assigned = [e for e in OutboxRepository(session).list_for(result.saga_id) if e.event_type == "ProbeSlotAssigned"]
    s.check("duplicate assign_probe_slot replayed from cache", replay.replayed,
            f"key={IdempotentStepExecutor.idempotency_key(ctx.saga_id, 'assign_probe_slot', StepDirection.FORWARD)}")
    s.check("probe slots for saga", len(_slot_states(factory, result.saga_id)) == 1, len(_slot_states(factory, result.saga_id)))
    s.check("ProbeSlotAssigned outbox rows", len(assigned) == 1, len(assigned))

    timeout_steps = [RegisterNodeStep(), FaultInjectingStep(AssignProbeSlotStep(), forward_failures=1,
                                                            forward_error=SagaStepTimeout), EnableAlertRuleStep()]
    timed_out = _quick_saga(factory, timeout_steps).start(_payload("SRV"))
    _collect(factory, s, timed_out.saga_id)
    s.check("timeout saga status", timed_out.status is SagaStatus.ROLLED_BACK, timed_out.status.value)
    s.check("release_probe_slot NO_OP_COMPENSATED",
            ("release_probe_slot", "COMPENSATE", "NO_OP_COMPENSATED", 1) in s.timeline, "see timeline")
    return s


def lab3_choreography(factory) -> Scenario:
    s = Scenario("Lab 3", "Choreographed offline-alert escalation",
                 "Webhook failure -> EscalationFailed -> incident ESCALATION_UNDELIVERED; duplicates ignored")
    transport = InMemoryEventBus()
    bus = OutboxEventBus(transport, factory)
    incidents = IncidentService(bus)
    calls = {"n": 0}

    def broken_webhook(_event) -> None:
        calls["n"] += 1
        raise ConnectionError("webhook gateway unreachable")

    NotificationService(bus, broken_webhook)
    offline = ProbeMarkedOffline(device_id=f"RTR-{uuid4().hex[:6].upper()}", ip_address="10.9.9.9")
    bus.publish(offline)
    published = transport.published
    bus.publish(published[-1])  # duplicate EscalationFailed delivery
    (incident,) = incidents.incidents.values()
    s.facts.append(("correlation_id", offline.correlation_id))
    s.check("single correlation_id", len({e.correlation_id for e in published}) == 1,
            len({e.correlation_id for e in published}))
    s.check("causation chain", all(c.causation_id == p.event_id for p, c in zip(published[:3], published[1:3])),
            " -> ".join(f"{e.event_type}({e.event_id[:8]})" for e in published[:3]))
    s.check("webhook attempts", calls["n"] == 3, calls["n"])
    s.check("incident status", incident.status == "ESCALATION_UNDELIVERED", incident.status)
    s.check("auto_paging rolled back", incident.auto_paging is False, incident.auto_paging)
    s.check("compensations (duplicate ignored)", incident.compensations == 1, incident.compensations)
    s.events = [e.event_type for e in published]
    return s


def lab4_dead_letter(factory) -> Scenario:
    s = Scenario("Lab 4", "Compensation retries, DLQ and operator recovery",
                 "Transient: ROLLED_BACK on attempt 3. Persistent: COMPENSATION_FAILED -> resume -> ROLLED_BACK")
    flaky = FaultInjectingStep(AssignProbeSlotStep(), compensate_failures=2)
    transient = _quick_saga(factory, [RegisterNodeStep(), flaky,
                                      FaultInjectingStep(EnableAlertRuleStep(), forward_failures=1)]).start(_payload("RTR"))
    s.check("transient failure saga", transient.status is SagaStatus.ROLLED_BACK and flaky.compensate_calls == 3,
            f"{transient.status.value} after {flaky.compensate_calls} release attempts")

    broken = FaultInjectingStep(AssignProbeSlotStep(), compensate_failures=99)
    saga = _quick_saga(factory, [RegisterNodeStep(), broken, FaultInjectingStep(EnableAlertRuleStep(), forward_failures=1)])
    failed = saga.start(_payload("RTR"))
    with factory() as session:
        dlq = session.scalars(select(SagaDeadLetter).where(SagaDeadLetter.saga_id == failed.saga_id)).one()
        dlq_info = f"step #{dlq.failed_step_index} {dlq.failed_step_name} ({dlq.error_type})"
    s.check("persistent failure saga", failed.status is SagaStatus.COMPENSATION_FAILED, failed.status.value)
    s.check("dead letter recorded", dlq.failed_step_name == "release_probe_slot", dlq_info)
    broken.heal()
    recovered = saga.resume_failed_compensation(failed.saga_id)
    s.check("after resume_failed_compensation", recovered.status is SagaStatus.ROLLED_BACK, recovered.status.value)
    s.facts.insert(0, ("recovered saga_id", failed.saga_id))
    _collect(factory, s, failed.saga_id)
    return s


SCENARIOS = (lab1_happy, lab1_rollback, lab2_idempotency, lab3_choreography, lab4_dead_letter)


def _print(scenario: Scenario) -> None:
    mark = "PASS" if scenario.passed else "FAIL"
    print(f"\n=== [{mark}] {scenario.lab}: {scenario.title}")
    print(f"    expected: {scenario.expected}")
    for label, value in scenario.facts:
        print(f"    - {label}: {value}")
    for name, direction, status, attempt in scenario.timeline:
        print(f"      {direction:<10} {name:<20} {status:<18} attempt {attempt}")
    if scenario.events:
        print(f"    events: {' -> '.join(scenario.events)}")


def _render_html(scenarios: list[Scenario], database: str) -> str:
    e = html.escape
    cards = []
    for sc in scenarios:
        facts = "".join(
            f"<li class='{'ok' if label.startswith('PASS') else 'bad' if label.startswith('FAIL') else ''}'>"
            f"<b>{e(label)}</b>: <code>{e(value)}</code></li>" for label, value in sc.facts
        )
        rows = "".join(
            f"<tr class='{e(d.lower())}'><td>{e(d)}</td><td>{e(n)}</td><td class='st-{e(st.lower())}'>{e(st)}</td><td>{a}</td></tr>"
            for n, d, st, a in sc.timeline
        )
        table = (f"<table><tr><th>Direction</th><th>Step</th><th>Status</th><th>Attempt</th></tr>{rows}</table>"
                 if rows else "")
        events = "".join(f"<span class='evt'>{e(ev)}</span>" for ev in sc.events)
        cards.append(
            f"<section class='card {'pass' if sc.passed else 'fail'}'><h2><span class='badge'>{e(sc.lab)}</span>"
            f"{e(sc.title)}<span class='result'>{'PASS' if sc.passed else 'FAIL'}</span></h2>"
            f"<p class='expected'>Expected: {e(sc.expected)}</p><ul>{facts}</ul>{table}"
            f"<div class='events'>{events}</div></section>"
        )
    passed = sum(sc.passed for sc in scenarios)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>NetPulse Saga Execution Report</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:2rem}}
h1{{margin:0 0 .25rem}} .meta{{color:#94a3b8;margin-bottom:1.5rem}}
.summary{{display:inline-block;padding:.4rem .9rem;border-radius:999px;background:{'#166534' if passed == len(scenarios) else '#991b1b'};font-weight:600}}
.card{{background:#1e293b;border-radius:12px;padding:1.2rem 1.5rem;margin:1rem 0;border-left:6px solid #22c55e}}
.card.fail{{border-left-color:#ef4444}} h2{{font-size:1.15rem;display:flex;gap:.6rem;align-items:center}}
.badge{{background:#3b82f6;border-radius:6px;padding:.1rem .5rem;font-size:.8rem}}
.result{{margin-left:auto;font-size:.85rem;color:#22c55e}} .fail .result{{color:#ef4444}}
.expected{{color:#94a3b8;margin:.25rem 0 .5rem}} ul{{padding-left:1.1rem}} li.ok b{{color:#4ade80}} li.bad b{{color:#f87171}}
code{{color:#fbbf24;word-break:break-all}} table{{border-collapse:collapse;width:100%;margin:.6rem 0;font-size:.9rem}}
th,td{{text-align:left;padding:.35rem .6rem;border-bottom:1px solid #334155}} tr.compensate td:first-child{{color:#f59e0b}}
tr.forward td:first-child{{color:#38bdf8}} .st-succeeded{{color:#4ade80}} .st-failed{{color:#f87171}} .st-no_op_compensated{{color:#a78bfa}}
.evt{{display:inline-block;background:#334155;border-radius:6px;padding:.15rem .5rem;margin:.15rem;font-size:.8rem}}
.evt+.evt::before{{content:"\\2192  ";color:#64748b}}
</style></head><body>
<h1>NetPulse Saga Execution Report</h1>
<div class="meta">Branch <code>saga-workflows</code> &middot; database <code>{e(database)}</code> &middot; generated {e(generated)}</div>
<div class="summary">{passed}/{len(scenarios)} scenarios passed</div>
{''.join(cards)}
</body></html>
"""


def run_demo(factory: sessionmaker[Session], report: Path | None, database: str) -> bool:
    scenarios = [scenario(factory) for scenario in SCENARIOS]
    for scenario in scenarios:
        _print(scenario)
    passed = sum(sc.passed for sc in scenarios)
    print(f"\n{passed}/{len(scenarios)} saga scenarios passed")
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(_render_html(scenarios, database), encoding="utf-8")
        print(f"HTML report written to {report}")
    return passed == len(scenarios)


def show_status(factory: sessionmaker[Session], saga_id: str) -> None:
    with factory() as session:
        repository = SagaRepository(session)
        saga = repository.get(saga_id)
        if saga is None:
            raise SystemExit(f"Saga {saga_id} not found")
        print(f"saga {saga.saga_id} [{saga.workflow_type}] status={saga.status} correlation_id={saga.correlation_id}")
        if saga.error_reason:
            print(f"  error: {saga.error_reason}")
        for log in repository.step_logs(saga_id):
            print(f"  {log.direction:<10} {log.step_name:<20} {log.status:<18} attempt {log.attempt}")
        for dead_letter in repository.open_dead_letters(saga_id):
            print(f"  DLQ: step #{dead_letter.failed_step_index} {dead_letter.failed_step_name} ({dead_letter.error_type})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.sagas.cli", description="NetPulse saga operator CLI")
    parser.add_argument("-v", "--verbose", action="store_true", help="print structured saga logs")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="run all saga lab scenarios against the configured database")
    demo.add_argument("--report", type=Path, default=Path("Saga/saga_report.html"))
    commands.add_parser("status", help="show a saga's step log").add_argument("saga_id")
    commands.add_parser("resume", help="resume a COMPENSATION_FAILED saga").add_argument("saga_id")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(name)s %(message)s")
    factory = sessionmaker(bind=SessionLocal.kw["bind"], autoflush=False, expire_on_commit=False)
    database = factory.kw["bind"].url.render_as_string(hide_password=True)

    if args.command == "demo":
        print(f"Running NetPulse saga labs against {database}")
        return 0 if run_demo(factory, args.report, database) else 1
    if args.command == "status":
        show_status(factory, args.saga_id)
        return 0
    try:
        result = TargetOnboardingSaga(factory).resume_failed_compensation(args.saga_id)
    except (LookupError, SagaNotRecoverableError) as error:
        print(f"cannot resume: {error}")
        return 2
    print(f"saga {result.saga_id} is now {result.status.value}")
    return 0 if result.status is SagaStatus.ROLLED_BACK else 1


if __name__ == "__main__":
    raise SystemExit(main())
