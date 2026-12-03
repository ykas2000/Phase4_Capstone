from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.sagas.steps import SagaContext, SagaStep, SagaStepError, StepResult


def simulated_deadlock() -> OperationalError:
    return OperationalError(
        "UPDATE probe_slots", {}, Exception(1213, "Deadlock found when trying to get lock")
    )


class FaultInjectingStep(SagaStep):
    """Wraps a real step and fails the next N forward/compensate calls (for drills and tests)."""

    def __init__(
        self, inner: SagaStep, *, forward_failures: int = 0, compensate_failures: int = 0,
        forward_error: type[Exception] = SagaStepError,
    ) -> None:
        self.inner = inner
        self.name = inner.name
        self.compensation_name = inner.compensation_name
        self.forward_event = inner.forward_event
        self.compensation_event = inner.compensation_event
        self.forward_failures = forward_failures
        self.compensate_failures = compensate_failures
        self.forward_error = forward_error
        self.forward_calls = 0
        self.compensate_calls = 0

    def execute(self, session: Session, ctx: SagaContext) -> StepResult:
        self.forward_calls += 1
        if self.forward_failures > 0:
            self.forward_failures -= 1
            raise self.forward_error(f"Injected {self.forward_error.__name__} in {self.name}")
        return self.inner.execute(session, ctx)

    def compensate(self, session: Session, ctx: SagaContext) -> StepResult:
        self.compensate_calls += 1
        if self.compensate_failures > 0:
            self.compensate_failures -= 1
            raise simulated_deadlock()
        return self.inner.compensate(session, ctx)

    def heal(self) -> None:
        self.forward_failures = 0
        self.compensate_failures = 0
