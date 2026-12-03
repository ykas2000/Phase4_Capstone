from collections import Counter, defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal, Protocol, TypeVar
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker
from typing_extensions import Self

from app.events import DeviceEvent
from app.repositories.saga_repository import OutboxRepository
from app.sagas.steps import log_event


class EventEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: str(uuid4()))
    event_type: str
    correlation_id: str = Field(default_factory=lambda: str(uuid4()))
    causation_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def caused_by(cls, parent: "EventEnvelope", **fields: object) -> Self:
        return cls(correlation_id=parent.correlation_id, causation_id=parent.event_id, **fields)


class ProbeMarkedOffline(EventEnvelope):
    event_type: Literal["ProbeMarkedOffline"] = "ProbeMarkedOffline"
    device_id: str
    ip_address: str | None = None

    @classmethod
    def from_device_event(cls, event: DeviceEvent, ip_address: str | None = None) -> "ProbeMarkedOffline":
        return cls(device_id=event.device_id, ip_address=ip_address, timestamp=event.occurred_at)


class IncidentOpened(EventEnvelope):
    event_type: Literal["IncidentOpened"] = "IncidentOpened"
    incident_id: str
    device_id: str


class EscalationNotified(EventEnvelope):
    event_type: Literal["EscalationNotified"] = "EscalationNotified"
    incident_id: str
    channel: str


class EscalationFailed(EventEnvelope):
    event_type: Literal["EscalationFailed"] = "EscalationFailed"
    incident_id: str
    reason: str
    attempts: int


E = TypeVar("E", bound=EventEnvelope)


class CyclicEventLoopError(RuntimeError):
    pass


class EventBus(Protocol):
    """Swappable transport: in-process today, Kafka/RabbitMQ later."""

    def subscribe(self, event_type: type[E], handler: Callable[[E], None]) -> None: ...

    def publish(self, event: EventEnvelope) -> None: ...


class InMemoryEventBus:
    def __init__(self, max_events_per_correlation: int = 50) -> None:
        self._subscribers: dict[type[EventEnvelope], list[Callable]] = defaultdict(list)
        self._queue: deque[EventEnvelope] = deque()
        self._dispatching = False
        self._per_correlation: Counter[str] = Counter()
        self._max_events = max_events_per_correlation
        self.published: list[EventEnvelope] = []

    def subscribe(self, event_type: type[E], handler: Callable[[E], None]) -> None:
        self._subscribers[event_type].append(handler)

    def publish(self, event: EventEnvelope) -> None:
        self._per_correlation[event.correlation_id] += 1
        if self._per_correlation[event.correlation_id] > self._max_events:
            self._queue.clear()
            raise CyclicEventLoopError(
                f"More than {self._max_events} events for correlation_id {event.correlation_id}"
            )
        self.published.append(event)
        log_event("choreography.published", event_type=event.event_type, event_id=event.event_id,
                  correlation_id=event.correlation_id, causation_id=event.causation_id)
        self._queue.append(event)
        if self._dispatching:
            return
        # Breadth-first dispatch keeps handler call stacks flat and event order deterministic.
        self._dispatching = True
        try:
            while self._queue:
                current = self._queue.popleft()
                for handler in list(self._subscribers[type(current)]):
                    handler(current)
        except Exception:
            self._queue.clear()
            raise
        finally:
            self._dispatching = False


class OutboxEventBus:
    """Persists every event to the transactional outbox before handing it to the transport."""

    def __init__(self, inner: EventBus, session_factory: sessionmaker[Session]) -> None:
        self._inner = inner
        self._session_factory = session_factory

    def subscribe(self, event_type: type[E], handler: Callable[[E], None]) -> None:
        self._inner.subscribe(event_type, handler)

    def publish(self, event: EventEnvelope) -> None:
        with self._session_factory.begin() as session:
            outbox = OutboxRepository(session)
            # A redelivered event is already in the outbox; only the transport sees it again.
            if not outbox.exists(event.event_id):
                outbox.add(
                    event.event_type, aggregate_id=event.correlation_id, correlation_id=event.correlation_id,
                    payload=event.model_dump(mode="json"), aggregate_type="alert_escalation",
                    event_id=event.event_id,
                )
        self._inner.publish(event)


@dataclass
class Incident:
    incident_id: str
    device_id: str
    correlation_id: str
    status: str = "OPEN"
    auto_paging: bool = True
    compensations: int = 0
    history: list[str] = field(default_factory=list)


class _DeduplicatingHandler:
    def __init__(self) -> None:
        self._processed: set[str] = set()

    def _first_delivery(self, event: EventEnvelope) -> bool:
        if event.event_id in self._processed:
            log_event("choreography.duplicate_ignored", handler=type(self).__name__,
                      event_type=event.event_type, event_id=event.event_id,
                      correlation_id=event.correlation_id)
            return False
        self._processed.add(event.event_id)
        return True


class IncidentService(_DeduplicatingHandler):
    def __init__(self, bus: EventBus) -> None:
        super().__init__()
        self._bus = bus
        self.incidents: dict[str, Incident] = {}
        bus.subscribe(ProbeMarkedOffline, self.on_probe_marked_offline)
        bus.subscribe(EscalationNotified, self.on_escalation_notified)
        bus.subscribe(EscalationFailed, self.on_escalation_failed)

    def on_probe_marked_offline(self, event: ProbeMarkedOffline) -> None:
        if not self._first_delivery(event):
            return
        if any(i.device_id == event.device_id and i.status != "RESOLVED" for i in self.incidents.values()):
            return
        incident = Incident(f"INC-{uuid4().hex[:8].upper()}", event.device_id, event.correlation_id)
        incident.history.append("OPEN")
        self.incidents[incident.incident_id] = incident
        self._bus.publish(IncidentOpened.caused_by(event, incident_id=incident.incident_id, device_id=event.device_id))

    def on_escalation_notified(self, event: EscalationNotified) -> None:
        if not self._first_delivery(event):
            return
        incident = self.incidents[event.incident_id]
        incident.status = "ESCALATED"
        incident.history.append("ESCALATED")

    def on_escalation_failed(self, event: EscalationFailed) -> None:
        """Compensating handler: undo auto-paging and flag the incident; emits nothing, so no loop."""
        if not self._first_delivery(event):
            return
        incident = self.incidents[event.incident_id]
        incident.status = "ESCALATION_UNDELIVERED"
        incident.auto_paging = False
        incident.compensations += 1
        incident.history.append("ESCALATION_UNDELIVERED")
        log_event("choreography.compensated", incident_id=incident.incident_id,
                  correlation_id=event.correlation_id, causation_id=event.event_id)


NotificationGateway = Callable[[IncidentOpened], None]


class NotificationService(_DeduplicatingHandler):
    def __init__(self, bus: EventBus, gateway: NotificationGateway, channel: str = "webhook", max_attempts: int = 3) -> None:
        super().__init__()
        self._bus = bus
        self._gateway = gateway
        self._channel = channel
        self._max_attempts = max_attempts
        bus.subscribe(IncidentOpened, self.on_incident_opened)

    def on_incident_opened(self, event: IncidentOpened) -> None:
        if not self._first_delivery(event):
            return
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                self._gateway(event)
            except Exception as error:
                last_error = error
                log_event("choreography.notification_retry", incident_id=event.incident_id,
                          correlation_id=event.correlation_id, attempt=attempt, error=repr(error))
                continue
            self._bus.publish(EscalationNotified.caused_by(event, incident_id=event.incident_id, channel=self._channel))
            return
        self._bus.publish(EscalationFailed.caused_by(
            event, incident_id=event.incident_id, reason=repr(last_error), attempts=self._max_attempts,
        ))
