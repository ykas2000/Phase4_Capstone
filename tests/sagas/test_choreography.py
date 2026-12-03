import json

import pytest

from app.events import DeviceEvent
from app.repositories.saga_repository import OutboxRepository
from app.sagas.choreography import (
    CyclicEventLoopError,
    EscalationFailed,
    EscalationNotified,
    EventEnvelope,
    IncidentOpened,
    IncidentService,
    InMemoryEventBus,
    NotificationService,
    OutboxEventBus,
    ProbeMarkedOffline,
)


class FlakyGateway:
    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def __call__(self, _event: IncidentOpened) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionError("webhook gateway unreachable")


def _wire(gateway) -> tuple[InMemoryEventBus, IncidentService, NotificationService]:
    bus = InMemoryEventBus()
    return bus, IncidentService(bus), NotificationService(bus, gateway)


def _assert_trace(events: list[EventEnvelope]) -> None:
    assert len({e.correlation_id for e in events}) == 1
    assert events[0].causation_id is None
    for parent, child in zip(events, events[1:]):
        assert child.causation_id == parent.event_id


def test_happy_path_escalates_with_full_trace() -> None:
    bus, incidents, _ = _wire(FlakyGateway(failures=0))

    bus.publish(ProbeMarkedOffline(device_id="RTR-101", ip_address="10.0.0.1"))

    assert [type(e) for e in bus.published] == [ProbeMarkedOffline, IncidentOpened, EscalationNotified]
    _assert_trace(bus.published)
    (incident,) = incidents.incidents.values()
    assert incident.status == "ESCALATED" and incident.auto_paging


def test_transient_gateway_failure_is_retried_inside_notification_service() -> None:
    gateway = FlakyGateway(failures=2)
    bus, incidents, _ = _wire(gateway)

    bus.publish(ProbeMarkedOffline(device_id="RTR-101"))

    assert gateway.calls == 3
    assert isinstance(bus.published[-1], EscalationNotified)


def test_webhook_failure_triggers_compensation_with_shared_correlation_id() -> None:
    bus, incidents, _ = _wire(FlakyGateway(failures=99))

    bus.publish(ProbeMarkedOffline(device_id="RTR-101", correlation_id="corr-offline-1"))

    assert [type(e) for e in bus.published] == [ProbeMarkedOffline, IncidentOpened, EscalationFailed]
    assert {e.correlation_id for e in bus.published} == {"corr-offline-1"}
    _assert_trace(bus.published)
    (incident,) = incidents.incidents.values()
    assert incident.status == "ESCALATION_UNDELIVERED"
    assert incident.auto_paging is False
    assert incident.compensations == 1
    assert incident.history == ["OPEN", "ESCALATION_UNDELIVERED"]
    assert bus.published[-1].attempts == 3


def test_duplicate_escalation_failed_is_ignored_by_event_id() -> None:
    bus, incidents, _ = _wire(FlakyGateway(failures=99))
    bus.publish(ProbeMarkedOffline(device_id="RTR-101"))
    failed = bus.published[-1]

    bus.publish(failed)
    bus.publish(failed)

    (incident,) = incidents.incidents.values()
    assert incident.compensations == 1
    assert len(bus.published) == 5  # 3 original events + 2 redeliveries, no new events emitted


def test_duplicate_probe_offline_does_not_open_second_incident() -> None:
    bus, incidents, _ = _wire(FlakyGateway(failures=0))
    offline = ProbeMarkedOffline(device_id="RTR-101")

    bus.publish(offline)
    bus.publish(offline)
    bus.publish(ProbeMarkedOffline(device_id="RTR-101"))

    assert len(incidents.incidents) == 1


def test_cyclic_event_loop_is_detected() -> None:
    bus = InMemoryEventBus(max_events_per_correlation=10)

    def echo(event: ProbeMarkedOffline) -> None:
        bus.publish(ProbeMarkedOffline.caused_by(event, device_id=event.device_id))

    bus.subscribe(ProbeMarkedOffline, echo)

    with pytest.raises(CyclicEventLoopError):
        bus.publish(ProbeMarkedOffline(device_id="RTR-LOOP"))


def test_device_event_bridges_into_choreography() -> None:
    event = ProbeMarkedOffline.from_device_event(DeviceEvent(event_type="status_changed", device_id="SW-7"))

    assert event.device_id == "SW-7" and event.event_type == "ProbeMarkedOffline"


def test_outbox_event_bus_persists_every_event(session_factory) -> None:
    bus = OutboxEventBus(InMemoryEventBus(), session_factory)
    IncidentService(bus)
    NotificationService(bus, FlakyGateway(failures=99))

    bus.publish(ProbeMarkedOffline(device_id="RTR-101", correlation_id="corr-outbox"))

    with session_factory() as session:
        rows = OutboxRepository(session).list_for("corr-outbox")
    assert [r.event_type for r in rows] == ["ProbeMarkedOffline", "IncidentOpened", "EscalationFailed"]
    assert json.loads(rows[1].payload_json)["causation_id"] == rows[0].event_id


def test_outbox_event_bus_redelivery_writes_no_duplicate_row(session_factory) -> None:
    transport = InMemoryEventBus()
    bus = OutboxEventBus(transport, session_factory)
    incidents = IncidentService(bus)
    NotificationService(bus, FlakyGateway(failures=99))
    bus.publish(ProbeMarkedOffline(device_id="RTR-101", correlation_id="corr-redeliver"))

    bus.publish(transport.published[-1])

    with session_factory() as session:
        assert len(OutboxRepository(session).list_for("corr-redeliver")) == 3
    assert next(iter(incidents.incidents.values())).compensations == 1
