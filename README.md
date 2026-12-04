# NetPulse – Distributed Saga Patterns

> **Branch:** `saga-workflows` · **Repository:** [ykas2000/Phase4_Capstone](https://github.com/ykas2000/Phase4_Capstone/tree/saga-workflows)
> **Lab guide:** [NetPulse_Saga_Patterns_Lab01.docx](NetPulse_Saga_Patterns_Lab01.docx) · **Live report:** [saga_report.html](saga_report.html)
> **Stack:** Python 3.12 · FastAPI · SQLAlchemy 2 · MySQL 8 (PyMySQL) · Alembic · Pydantic v2 · Pytest

![Saga execution report – summary](screenshots/00_saga_report_summary.png)

---

<img width="2879" height="1732" alt="Screenshot 2026-11-30 113258" src="https://github.com/user-attachments/assets/d83c204b-aac3-4842-9ace-06fc35878be7" />

<img width="2879" height="1722" alt="Screenshot 2026-11-30 113315" src="https://github.com/user-attachments/assets/5675a319-14ab-4e3d-8e48-7159e184710a" />

<img width="2879" height="1720" alt="Screenshot 2026-11-30 113326" src="https://github.com/user-attachments/assets/b2bae274-f35b-49b8-a39a-872c894a8c2c" />

<img width="2879" height="1724" alt="Screenshot 2026-11-30 113411" src="https://github.com/user-attachments/assets/410ee463-f405-4c7c-9747-04e998d1b0e7" />

## Saga Report 

<img width="2879" height="1723" alt="Screenshot 2026-12-03 144508" src="https://github.com/user-attachments/assets/317c9147-a58c-43c3-aba5-ba3711d637fe" />

<img width="2879" height="1632" alt="Screenshot 2026-12-03 144943" src="https://github.com/user-attachments/assets/e6061721-fb8c-4c1c-9ae1-98bfc2129c34" />

<img width="2879" height="1411" alt="Screenshot 2026-12-03 144522" src="https://github.com/user-attachments/assets/05cc5a98-85ad-424f-879e-b8ecd68a6eb4" />

<img width="2879" height="1640" alt="Screenshot 2026-12-03 145004" src="https://github.com/user-attachments/assets/e8f2f694-a33f-40e5-adce-fd2cb940f1ea" />




## Table of Contents

1. [Project Description](#1-project-description)
2. [What a Saga Is and Why NetPulse Needs One](#2-what-a-saga-is-and-why-netpulse-needs-one)
3. [Architecture Overview](#3-architecture-overview)
4. [Lab 00 – Setup & Workspace Preparation](#4-lab-00--setup--workspace-preparation)
5. [Lab 01 – Orchestrated Provisioning Saga](#5-lab-01--orchestrated-provisioning-saga-with-compensating-actions)
6. [Lab 02 – Idempotent Retries & Transactional Outbox](#6-lab-02--idempotent-retries--transactional-outbox)
7. [Lab 03 – Event-Driven Choreography Saga](#7-lab-03--event-driven-choreography-saga)
8. [Lab 04 – Partial Compensation Failure & Dead-Letter Recovery](#8-lab-04--partial-compensation-failure--dead-letter-recovery)
9. [Database Schema](#9-database-schema)
10. [Step-by-Step: How to Run Everything](#10-step-by-step-how-to-run-everything)
11. [Execution Results & Screenshots](#11-execution-results--screenshots)
12. [Issues Found and Fixed](#12-issues-found-and-fixed)
13. [Pattern Selection Quick Reference](#13-pattern-selection-quick-reference)
14. [Files Added / Changed](#14-files-added--changed)
15. [Conclusion](#15-conclusion)

---

## 1. Project Description

**NetPulse** is a network-monitoring platform built as a FastAPI modular monolith. Before this work it
already had:

- A REST API (`/devices`, `/alerts`, `/health`) with Pydantic request/response schemas (`app/models.py`).
- A **repository layer** with an in-memory and a MySQL implementation (`MySqlDeviceRepository`).
- SQLAlchemy ORM models (`devices`, `alerts`) and Alembic migrations.
- A React + Vite frontend dashboard.

Each REST operation touched one table in one transaction. Real network automation is different: onboarding
a device into a monitoring system touches **several resources** (the inventory record, a polling-worker
slot, alerting rules), and alert escalation spans **several services** (incidents, notifications). A single
ACID transaction can't span all of them, so a failure part-way through leaves the system inconsistent.

This lab adds **Saga patterns** to NetPulse so that these multi-step workflows either **complete fully** or
are **semantically undone**, even with network timeouts, duplicate message delivery, DB deadlocks and
failing compensations.

| Lab | Capability added to NetPulse |
|---|---|
| **01** | Central `TargetOnboardingSaga` orchestrator with LIFO compensating actions |
| **02** | Idempotency keys + transactional outbox for exactly-once step effects |
| **03** | Event-driven choreography for offline-alert escalation, with compensating events |
| **04** | Bounded exponential-backoff retries, dead-letter queue and operator recovery |

---

## 2. What a Saga Is and Why NetPulse Needs One

A **Saga** is a sequence of local transactions $T_1, T_2, \dots, T_n$. Each $T_i$ has a **compensating
transaction** $C_i$ that semantically undoes it. If $T_k$ fails, the saga runs the compensations of the
completed steps in reverse order:

$$
T_1 \rightarrow T_2 \rightarrow \dots \rightarrow T_{k-1} \rightarrow \underbrace{T_k}_{\text{fails}} \;\Longrightarrow\; C_{k-1} \rightarrow \dots \rightarrow C_2 \rightarrow C_1
$$

There are two ways to coordinate a saga:

```mermaid
flowchart LR
    subgraph ORCH["Orchestration (Labs 1, 2, 4)"]
        direction TB
        O((Orchestrator)) -->|command| S1[register_node]
        O -->|command| S2[assign_probe_slot]
        O -->|command| S3[enable_alert_rule]
    end
    subgraph CHOR["Choreography (Lab 3)"]
        direction TB
        P[Probe] -- ProbeMarkedOffline --> I[IncidentService]
        I -- IncidentOpened --> N[NotificationService]
        N -- EscalationFailed --> I
    end
```

| | Orchestration | Choreography |
|---|---|---|
| Control | One central state machine | Each service reacts to events |
| Visibility | Saga state in one table | Reconstructed from correlation/causation IDs |
| Best for | Ordered provisioning with strict rollback | Loosely coupled, cross-domain reactions |
| NetPulse use | Target onboarding | Offline-alert escalation |

---

## 3. Architecture Overview

```mermaid
flowchart TB
    subgraph CLI["Operator CLI  (python -m app.sagas.cli)"]
        DEMO[demo] --- STATUS[status] --- RESUME[resume]
    end

    subgraph SAGAS["app/sagas/"]
        ORCH["orchestrator.py<br/>TargetOnboardingSaga<br/>RetryPolicy · DLQ · resume"]
        STEPS["steps.py<br/>RegisterNode · AssignProbeSlot · EnableAlertRule<br/>IdempotentStepExecutor"]
        CHOREO["choreography.py<br/>EventEnvelope · EventBus<br/>IncidentService · NotificationService"]
        MODELS["models.py<br/>SagaExecution · SagaStepLog · SagaDeadLetter<br/>OutboxEvent · SagaIdempotencyKey · ProbeSlot · AlertRule"]
        FAULT["fault_injection.py<br/>FaultInjectingStep"]
    end

    subgraph REPO["app/repositories/saga_repository.py"]
        R1[SagaRepository] --- R2[OutboxRepository] --- R3[IdempotencyRepository] --- R4[ProvisioningRepository]
    end

    DB[("MySQL netpulse_db<br/>devices · alerts<br/>+ 7 saga tables")]
    EXIST["Existing NetPulse<br/>app/db/models.py (Device)<br/>app/events.py (DeviceEvent)<br/>app/models.py (DeviceCreate)"]

    CLI --> ORCH
    CLI --> CHOREO
    ORCH --> STEPS
    STEPS --> REPO
    ORCH --> REPO
    CHOREO --> R2
    REPO --> DB
    MODELS -.-> DB
    STEPS -.reuses.-> EXIST
    CHOREO -.bridges DeviceEvent.-> EXIST
    FAULT -.wraps.-> STEPS
```

**Design principles applied (SOLID):**

- **Single Responsibility:** each step class does one business action and its undo. The executor handles
  idempotency and the outbox. The orchestrator handles sequencing, retries and the DLQ.
- **Open/Closed:** new workflows add `SagaStep` subclasses without changing the orchestrator.
- **Liskov:** `FaultInjectingStep` can stand in for any real step.
- **Interface Segregation:** `EventBus` is a two-method `Protocol` (`subscribe`, `publish`).
- **Dependency Inversion:** the orchestrator takes a `sessionmaker`, a step list, a `RetryPolicy` and a
  `sleep` function, so tests inject SQLite and a no-op sleep.

---

## 4. Lab 00 – Setup & Workspace Preparation

| Doc instruction | What was done |
|---|---|
| Create a dedicated feature branch | `git checkout -b saga-workflows` (pushed to GitHub) |
| Create `app/sagas/` with `__init__.py`, `orchestrator.py`, `steps.py`, `models.py`, `choreography.py` | ✅ Created, plus `cli.py` and `fault_injection.py` |
| Create `tests/sagas/` with `test_onboarding_saga.py`, `test_idempotency.py`, `test_choreography.py` | ✅ Created, plus `conftest.py` |
| Prime Copilot with NetPulse context | Reused the existing `Base`, `Device`, `utc_now`, `DeviceCreate`, `DeviceEvent` and repository conventions |

**Environment issue fixed during setup:** `alembic current` failed with
`(1045) Access denied for user 'netpulse_user'@'localhost'` because the MySQL password didn't match
`.env`. The local user's password was realigned to `.env` (via `sudo mysql`, without printing the secret).
Then `alembic upgrade head` was applied.

![Branch and Alembic migrations](screenshots/07_branch_alembic.png)

---

## 5. Lab 01 – Orchestrated Provisioning Saga with Compensating Actions

**Objective:** onboard a new network device in three dependent steps. If a later step fails, undo the
earlier ones automatically.

### 5.1 Steps and their compensations

| # | Forward step | What it does | Compensation | What the undo does |
|---|---|---|---|---|
| 1 | `register_node` | Inserts the `devices` row with `provisioning_status='PROVISIONING'` | `deactivate_node` | Sets `DEPROVISIONED` (**semantic undo, no hard delete**) |
| 2 | `assign_probe_slot` | Reserves a polling worker slot (least-loaded of `poller-1..3`) | `release_probe_slot` | Marks the slot `RELEASED` |
| 3 | `enable_alert_rule` | Creates an `OFFLINE_THRESHOLD` alert rule | `disable_alert_rule` | Sets `enabled = false` |

On success the orchestrator flips the node to `ACTIVE` and emits `TargetOnboarded`.

### 5.2 Saga state machine

```mermaid
stateDiagram-v2
    [*] --> PENDING : start()
    PENDING --> RUNNING
    RUNNING --> RUNNING : step i committed
    RUNNING --> COMPLETED : all steps done (node ACTIVE)
    RUNNING --> COMPENSATING : step raised error
    COMPENSATING --> ROLLED_BACK : all compensations done
    COMPENSATING --> COMPENSATION_FAILED : compensation failed 3x (Lab 4)
    COMPENSATION_FAILED --> COMPENSATING : resume_failed_compensation()
    COMPLETED --> [*]
    ROLLED_BACK --> [*]
```

### 5.3 Orchestrator execution loop

```mermaid
flowchart TD
    A([start payload]) --> B[Validate with OnboardingRequest<br/>persist SagaExecution PENDING]
    B --> C[status = RUNNING, stack = empty]
    C --> D{next step?}
    D -- no --> Z[Activate node + TargetOnboarded<br/>status = COMPLETED]
    D -- yes --> E[Run step in its OWN transaction]
    E -- ok --> F[push index on stack<br/>persist compensation_stack_json]
    F --> D
    E -- SagaStepTimeout --> G[push failed index too<br/>outcome unknown]
    E -- other error --> H[status = COMPENSATING<br/>save error_reason]
    G --> H
    H --> I{stack empty?}
    I -- no --> J[pop top = LIFO<br/>run compensation with retry]
    J -- ok --> I
    J -- failed 3x --> K[[Lab 4: Dead-letter]]
    I -- yes --> L[status = ROLLED_BACK]
```

### 5.4 Rollback sequence when step 3 fails

```mermaid
sequenceDiagram
    autonumber
    participant O as TargetOnboardingSaga
    participant DB as MySQL
    O->>DB: TX1 register_node (devices PROVISIONING) COMMIT
    O->>DB: TX2 assign_probe_slot (probe_slots RESERVED) COMMIT
    O-xDB: TX3 enable_alert_rule raises SagaStepError ROLLBACK
    Note over O: status = COMPENSATING, stack = [0, 1]
    O->>DB: TX4 release_probe_slot (slot RELEASED) COMMIT
    O->>DB: TX5 deactivate_node (DEPROVISIONED, row kept) COMMIT
    Note over O: status = ROLLED_BACK
```

### 5.5 Invariants checked (doc Step 3)

| Invariant | How it is guaranteed | Test |
|---|---|---|
| **LIFO compensation order** | Completed indexes are pushed onto a stack and popped from the top | `test_step3_failure_rolls_back_in_lifo_order` |
| **Isolated transaction per step** | Each step runs in `session_factory.begin()`. A second connection sees step 1 committed while step 2 is running | `test_each_forward_step_commits_before_the_next_starts` |
| **Semantic undo, not hard delete** | `deactivate_node` sets `DEPROVISIONED` and only touches nodes still `PROVISIONING` | `test_duplicate_device_fails_without_touching_existing_node` |
| **Structured logs with correlation_id** | Every log line is JSON with `saga_id`, `correlation_id`, `step`, `direction`, `attempt` | see [§11.6](#116-structured-json-logs) |

![Lab 1 happy path](screenshots/02_lab1_happy_path.png)
![Lab 1 LIFO rollback](screenshots/03_lab1_lifo_rollback.png)

---

## 6. Lab 02 – Idempotent Retries & Transactional Outbox

**Objective:** make every step safe against timeouts and duplicate deliveries. Retrying a step that
already succeeded must not repeat its side effects.

### 6.1 Deterministic idempotency key

```
{saga_id}:{step_name}:{direction}      e.g. 9f8a…:assign_probe_slot:FORWARD
```

### 6.2 `IdempotentStepExecutor` – one atomic unit per step

```mermaid
flowchart TD
    A([run step, direction]) --> B[BEGIN transaction]
    B --> C{idempotency key exists<br/>and SUCCEEDED / NO_OP?}
    C -- yes --> R[Return cached result<br/>replayed = true<br/>no side effects]
    C -- no --> D[Execute business mutation]
    D --> E{no-op?}
    E -- yes --> F[record key NO_OP_COMPENSATED<br/>step log, no outbox event]
    E -- no --> G[record key SUCCEEDED<br/>+ outbox event StepCompleted / StepCompensated<br/>+ step log]
    F --> H[COMMIT]
    G --> H
    D -- exception --> X[ROLLBACK: no state, no key, no event<br/>log FAILED in separate TX]
    H -- IntegrityError on key --> Y[Concurrent duplicate won<br/>re-read and return cached]
```

Because the **business change, idempotency key and outbox event are written in the same commit**, there are
only two possible outcomes: all three are stored, or none are.

### 6.3 Outbox events

| Step | Forward event | Compensation event |
|---|---|---|
| register_node | `NodeRegistered` | `NodeDeactivated` |
| assign_probe_slot | `ProbeSlotAssigned` | `ProbeSlotReleased` |
| enable_alert_rule | `AlertRuleEnabled` | `AlertRuleDisabled` |
| (saga completed) | `TargetOnboarded` | – |
| (Lab 4 DLQ) | `SagaInterventionRequired` **HIGH** | – |

Each payload contains `saga_event` (`StepCompleted` or `StepCompensated`), `step_name`, `idempotency_key`
and the step result.

### 6.4 Empty / no-op compensations (doc Step 3)

If `assign_probe_slot` **times out** (`SagaStepTimeout`), the orchestrator can't know whether it
succeeded, so it pushes that step onto the compensation stack too. `release_probe_slot` finds no active
reservation, records `NO_OP_COMPENSATED`, and rollback continues to `deactivate_node`.

### 6.5 Verification

| Expected assertion (doc) | Test |
|---|---|
| Calling `assign_probe_slot` twice allocates exactly 1 slot | `test_duplicate_assign_probe_slot_allocates_exactly_one_slot` |
| Outbox has exactly 1 `ProbeSlotAssigned` row | same test + `test_outbox_event_is_written_in_same_commit_as_state` |
| Compensating an unexecuted step is a clean no-op | `test_compensating_unexecuted_step_is_a_clean_no_op` |
| *(extra)* 4 concurrent duplicate deliveries give 1 slot | `test_concurrent_duplicate_deliveries_allocate_one_slot` |
| *(extra)* Timeout leads to NO_OP then rollback | `test_timeout_before_reservation_compensates_as_no_op_then_rolls_back` |

![Lab 2 idempotency](screenshots/04_lab2_idempotency.png)

---

## 7. Lab 03 – Event-Driven Choreography Saga

**Objective:** model offline-alert escalation as decentralized services that react to domain events, with
no central orchestrator.

### 7.1 Event envelope

Every event extends `EventEnvelope`:

| Field | Purpose |
|---|---|
| `event_id` | Unique ID (UUID), used for de-duplication |
| `correlation_id` | Same for every event in one escalation flow |
| `causation_id` | `event_id` of the parent event that caused this one |
| `timestamp` | UTC time |

`EventEnvelope.caused_by(parent, ...)` **always** copies `correlation_id` and sets
`causation_id = parent.event_id`. Handlers can't forget to propagate trace IDs.

### 7.2 Forward and compensation chains

```mermaid
sequenceDiagram
    autonumber
    participant P as Probe / DeviceEvent
    participant BUS as EventBus (in-process, swappable for Kafka/RabbitMQ)
    participant INC as IncidentService
    participant NOT as NotificationService
    participant GW as Webhook / Email gateway

    P->>BUS: ProbeMarkedOffline (corr=C, cause=none)
    BUS->>INC: deliver
    INC->>INC: create incident OPEN, auto_paging = true
    INC->>BUS: IncidentOpened (corr=C, cause=ProbeMarkedOffline.id)
    BUS->>NOT: deliver
    loop up to 3 attempts
        NOT->>GW: dispatch
        GW--xNOT: ConnectionError
    end
    alt gateway succeeded
        NOT->>BUS: EscalationNotified (corr=C)
        BUS->>INC: status = ESCALATED
    else all attempts failed
        NOT->>BUS: EscalationFailed (corr=C, cause=IncidentOpened.id)
        BUS->>INC: compensating handler
        INC->>INC: status = ESCALATION_UNDELIVERED, auto_paging = false
        Note over INC: emits nothing, so no event loop
    end
```

### 7.3 Safety mechanisms

| Mechanism | Implementation |
|---|---|
| Duplicate delivery ignored | `_DeduplicatingHandler` keeps processed `event_id`s per service |
| No duplicate incidents | Business-key check: one unresolved incident per device |
| Cyclic-loop prevention | Bus raises `CyclicEventLoopError` after 50 events per `correlation_id`. Compensating handlers emit no further events |
| Flat call stacks | Breadth-first queue dispatch, no recursive publish |
| Durable events | `OutboxEventBus` writes each event to `outbox_events` (idempotent on `event_id`) before dispatch |
| Integration with existing NetPulse | `ProbeMarkedOffline.from_device_event(DeviceEvent)` bridges `app/events.py` |

![Lab 3 choreography](screenshots/05_lab3_choreography.png)

---

## 8. Lab 04 – Partial Compensation Failure & Dead-Letter Recovery

**Objective:** handle the case where the **compensation itself fails** (e.g. a MySQL deadlock, error 1213).

### 8.1 Bounded exponential backoff with jitter

$$
\text{delay}(n) \sim \mathcal{U}\!\left(\tfrac{c_n}{2},\; c_n\right), \qquad c_n = \min\!\left(\text{max\_delay},\; \text{base\_delay}\cdot 2^{\,n-1}\right)
$$

Defaults: `max_attempts = 3`, `base_delay = 0.2 s`, `max_delay = 2 s`. Each attempt runs in a fresh transaction.

### 8.2 Dead-letter and recovery flow

```mermaid
flowchart TD
    A[Compensation attempt n] -->|success| OK[pop stack, continue LIFO]
    A -->|error| B{n < 3?}
    B -- yes --> S[sleep backoff with jitter] --> A
    B -- no --> C[[One transaction:<br/>status = COMPENSATION_FAILED<br/>SagaDeadLetter row: step index, stack trace, payload<br/>Outbox SagaInterventionRequired HIGH]]
    C --> D{{Operator fixes dependency}}
    D --> E["python -m app.sagas.cli resume SAGA_ID<br/>resume_failed_compensation()"]
    E --> F[Reload payload + remaining stack<br/>restart at exact failed step]
    F --> OK
    OK --> G[status = ROLLED_BACK<br/>dead letter resolved_at set]
```

### 8.3 Fault-injection tests (doc Step 3)

| Scenario | Setup | Result |
|---|---|---|
| **Transient failure** | `release_probe_slot` fails twice with a simulated deadlock and succeeds on attempt 3 | `ROLLED_BACK`, 2 backoff sleeps, no dead letter |
| **Persistent failure and recovery** | Fails on all 3 attempts, then `heal()` and `resume_failed_compensation()` | `COMPENSATION_FAILED`, then dead letter + HIGH event, then `ROLLED_BACK`, dead letter resolved |

![Lab 4 DLQ and recovery](screenshots/06_lab4_dlq_recovery.png)

---

## 9. Database Schema

Migration **`20261203_0003`** adds `devices.provisioning_status` and seven tables:

```mermaid
erDiagram
    devices ||--o{ probe_slots : "polled by"
    devices ||--o{ alert_rules : "has"
    devices ||--o{ alerts : "raises"
    saga_executions ||--o{ saga_step_logs : "logs"
    saga_executions ||--o{ saga_dead_letters : "parks"
    saga_executions ||..o{ saga_idempotency_keys : "saga_id"
    saga_executions ||..o{ outbox_events : "aggregate_id"

    devices {
        string device_id PK
        string name
        string ip_address
        string status "online/offline"
        string provisioning_status "PROVISIONING/ACTIVE/DEPROVISIONED"
    }
    saga_executions {
        string saga_id PK
        string correlation_id
        string workflow_type
        string status
        int current_step
        text payload_json
        text compensation_stack_json
        text error_reason
    }
    saga_step_logs {
        int id PK
        string saga_id FK
        string step_name
        string direction "FORWARD/COMPENSATE"
        string status "SUCCEEDED/FAILED/NO_OP_COMPENSATED"
        int attempt
    }
    saga_dead_letters {
        int id PK
        string saga_id FK
        int failed_step_index
        string failed_step_name
        text stack_trace
        text payload_json
        datetime resolved_at
    }
    outbox_events {
        int id PK
        string event_id UK
        string aggregate_id
        string event_type
        string priority "NORMAL/HIGH"
        string correlation_id
        text payload_json
        datetime published_at
    }
    saga_idempotency_keys {
        string idempotency_key PK
        string saga_id
        string status
        text result_json
    }
    probe_slots {
        int id PK
        string device_id FK
        string worker_id
        string saga_id
        string status "RESERVED/RELEASED"
    }
    alert_rules {
        int id PK
        string device_id FK
        string rule_type
        int threshold_seconds
        bool enabled
        string saga_id
    }
```

The migration is reversible. `alembic downgrade 20261127_0002` followed by `alembic upgrade head` was verified.

---

## 10. Step-by-Step: How to Run Everything

### Step 1 – Get the branch

```bash
git clone https://github.com/ykas2000/Phase4_Capstone.git NetPulse
cd NetPulse
git checkout saga-workflows
```

### Step 2 – Python environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Step 3 – Configure MySQL

```bash
cp .env.example .env          # then edit MYSQL_* / DATABASE_URL with your credentials
```

If the database or user doesn't exist yet:

```bash
sudo mysql -e "CREATE DATABASE IF NOT EXISTS netpulse_db;
  CREATE USER IF NOT EXISTS 'netpulse_user'@'localhost' IDENTIFIED BY '<your-password>';
  GRANT ALL PRIVILEGES ON netpulse_db.* TO 'netpulse_user'@'localhost'; FLUSH PRIVILEGES;"
```

> If `alembic` reports `1045 Access denied`, the password in `.env` doesn't match MySQL. Update one to
> match the other.

### Step 4 – Apply migrations

```bash
alembic upgrade head
alembic current              # -> 20261203_0003 (head)
```

### Step 5 – Run the lab tests (one per lab, as in the doc)

```bash
pytest tests/sagas/test_onboarding_saga.py -v    # Lab 1 + Lab 4
pytest tests/sagas/test_idempotency.py -v        # Lab 2
pytest tests/sagas/test_choreography.py -v       # Lab 3
pytest tests -q                                  # whole suite (40 tests, incl. MySQL integration)
```

### Step 6 – Execute the sagas against MySQL

```bash
python -m app.sagas.cli demo                 # runs all 5 lab scenarios, writes Saga/saga_report.html
python -m app.sagas.cli -v demo              # same + structured JSON logs
```

### Step 7 – Operator commands

```bash
python -m app.sagas.cli status <saga_id>     # step-by-step log + open dead letters
python -m app.sagas.cli resume <saga_id>     # resume a COMPENSATION_FAILED saga
```

### Step 8 – View the final report in a browser (Live Server)

- **VS Code Live Server:** right-click `Saga/saga_report.html` and choose **Open with Live Server**, or
- **Without the extension:**

  ```bash
  cd Saga && python3 -m http.server 5500 --bind 127.0.0.1
  # open http://127.0.0.1:5500/saga_report.html
  ```

### Step 9 – Inspect the persisted state (optional)

```bash
sudo mysql netpulse_db -e "SELECT status, COUNT(*) FROM saga_executions GROUP BY status;"
sudo mysql netpulse_db -e "SELECT event_type, priority, COUNT(*) FROM outbox_events GROUP BY 1,2;"
```

---

## 11. Execution Results & Screenshots

### 11.1 Final Saga Execution Report (Live Server, 5/5 passed)

![Full saga execution report](screenshots/01_saga_report_full.png)

### 11.2 Saga execution in the terminal

![python -m app.sagas.cli demo](screenshots/10_cli_demo.png)

### 11.3 Saga test suite – 24 tests

![pytest tests/sagas -v](screenshots/08_pytest_sagas.png)

### 11.4 Full NetPulse test suite – 40 passed, 0 skipped

![pytest tests -q](screenshots/09_pytest_full.png)

### 11.5 Operator CLI – status and guarded resume

`resume` refuses sagas that aren't in `COMPENSATION_FAILED`, so an operator can't accidentally re-run a
finished rollback.

![status and resume](screenshots/11_cli_status_resume.png)

### 11.6 Structured JSON logs

Every line carries `saga_id` and `correlation_id`. Note `saga.step.replayed` (Lab 2 duplicate) and
`saga.step.no_op` (Lab 2 timeout).

![structured logs](screenshots/12_structured_logs.png)

### 11.7 Saga state persisted in MySQL

![MySQL state](screenshots/13_mysql_state.png)

### 11.8 Results summary

| Lab | Scenario | Expected | Actual |
|---|---|---|---|
| 1 | Happy path | `COMPLETED`, node `ACTIVE`, slot `RESERVED`, rule enabled | ✅ |
| 1 | Step 3 failure | `ROLLED_BACK`, LIFO `release_probe_slot` → `deactivate_node` | ✅ |
| 2 | Duplicate delivery | 1 slot, 1 `ProbeSlotAssigned` | ✅ |
| 2 | Timeout | `release_probe_slot` = `NO_OP_COMPENSATED`, then `ROLLED_BACK` | ✅ |
| 3 | Webhook failure | `EscalationFailed` → `ESCALATION_UNDELIVERED`, single `correlation_id`, duplicate ignored | ✅ |
| 4 | Transient deadlock | `ROLLED_BACK` on attempt 3 | ✅ |
| 4 | Persistent failure | `COMPENSATION_FAILED` → DLQ + HIGH event → resume → `ROLLED_BACK` | ✅ |

---

## 12. Issues Found and Fixed

| # | Issue | Root cause | Fix |
|---|---|---|---|
| 1 | `alembic` → `1045 Access denied` | MySQL user password didn't match `.env` | Realigned the local MySQL user password to `.env`, then ran `alembic upgrade head` |
| 2 | `pytest` couldn't import `app` when run directly | No pytest path config | Added `[tool.pytest.ini_options] pythonpath = ["."]` to `pyproject.toml` |
| 3 | Duplicate `ProbeMarkedOffline` opened a 2nd incident | Dedupe only checked `OPEN`, but the incident was already `ESCALATED` | Check for any unresolved incident (`status != RESOLVED`) |
| 4 | `IntegrityError 1062` on `outbox_events.event_id` during the MySQL demo | Redelivering an event through `OutboxEventBus` re-inserted the same `event_id` | Outbox write is now idempotent (`OutboxRepository.exists`), with a regression test |
| 5 | `resume` on a non-failed saga printed a traceback | Unhandled domain exception in the CLI | CLI prints `cannot resume: …` and exits with code 2 |
| 6 | Transaction-isolation test was unreliable on SQLite `:memory:` | `StaticPool` shares one connection between sessions | Tests use a file-backed SQLite DB in `tmp_path` |
| 7 | `devices.status` is `VARCHAR(10)` and API-validated as `online/offline` | `PROVISIONING`/`DEPROVISIONED` wouldn't fit or validate | Added a separate `provisioning_status` column, so the REST API is unaffected |

---

## 13. Pattern Selection Quick Reference

| NetPulse workflow | Recommended pattern | Primary mechanism | Rollback strategy |
|---|---|---|---|
| Target onboarding & probe provisioning | **Orchestration** (Labs 1 & 2) | `TargetOnboardingSaga` state machine + outbox | Deterministic LIFO compensation + DLQ |
| Offline alert & ticket escalation | **Choreography** (Lab 3) | `EventEnvelope` pub/sub (`ProbeMarkedOffline` → `IncidentOpened`) | Compensating failure events (`EscalationFailed`) |
| Multi-region poller failover | **Hybrid** | Orchestrator shifts probe pools, then emits `FailoverCompleted` | Orchestrated pool revert + downstream cache invalidation |

---

## 14. Files Added / Changed

| File | Purpose |
|---|---|
| [app/sagas/models.py](../app/sagas/models.py) | Saga enums, `OnboardingRequest`, 7 SQLAlchemy tables |
| [app/sagas/steps.py](../app/sagas/steps.py) | `SagaStep` contract, 3 steps + compensations, `IdempotentStepExecutor` |
| [app/sagas/orchestrator.py](../app/sagas/orchestrator.py) | `TargetOnboardingSaga`, `RetryPolicy`, DLQ, `resume_failed_compensation` |
| [app/sagas/choreography.py](../app/sagas/choreography.py) | Event schemas, `EventBus`, `OutboxEventBus`, Incident/Notification services |
| [app/sagas/fault_injection.py](../app/sagas/fault_injection.py) | `FaultInjectingStep` for failure drills |
| [app/sagas/cli.py](../app/sagas/cli.py) | Operator CLI (`demo`, `status`, `resume`) + HTML report |
| [app/repositories/saga_repository.py](../app/repositories/saga_repository.py) | Saga, Outbox, Idempotency, Provisioning repositories |
| [alembic/versions/20261203_0003_add_saga_tables.py](../alembic/versions/20261203_0003_add_saga_tables.py) | Migration for all saga tables |
| [app/db/models.py](../app/db/models.py) | `Device.provisioning_status` |
| [alembic/env.py](../alembic/env.py) | Registers saga tables for Alembic |
| [tests/sagas/](../tests/sagas/) | 24 tests: Lab 1 & 4 (7), Lab 2 (8), Lab 3 (9) |
| [pyproject.toml](../pyproject.toml) | `pythonpath` for pytest |
| [CHANGELOG.md](../CHANGELOG.md) | Unreleased `saga-workflows` entry |
| [Saga/saga_report.html](saga_report.html) | Generated execution report |

---

## 15. Conclusion

All four labs in the *NetPulse Saga Patterns* workbook were implemented against the real NetPulse codebase
and verified end-to-end on MySQL:

- **Lab 1:** Device onboarding is now an **orchestrated saga**. Each step commits on its own, and a failure
  rolls back the completed steps in **strict LIFO order**. Rollbacks keep the device row and mark it
  `DEPROVISIONED`, so audit history survives.
- **Lab 2:** **Deterministic idempotency keys** plus the **transactional outbox** give exactly-once effects.
  Duplicate or concurrent deliveries never double-allocate a probe slot or duplicate an event. Compensating
  a step that never ran is a recorded **no-op**.
- **Lab 3:** Offline-alert escalation is a **choreographed saga**. Services stay decoupled and react to
  typed events whose `correlation_id`/`causation_id` chain allows full trace reconstruction. Failures
  trigger a **compensating event**. Duplicate deliveries and cyclic loops are handled safely.
- **Lab 4:** Failing compensations are retried with **bounded, jittered exponential backoff**. If they still
  fail, the saga is **dead-lettered** with full diagnostics and a **HIGH-priority intervention event**.
  An operator can **resume** from the exact failed step once the dependency recovers.

**Verification:** 24 saga tests and 40 total tests pass (MySQL integration tests included). The operator CLI
runs all 5 lab scenarios against MySQL with **5/5 passing**, and the results are viewable as a live HTML
report.

**Key takeaways:**

1. Choose **orchestration** when order and rollback must be deterministic, and **choreography** when domains
   should stay independent.
2. **Every step and every compensation must be idempotent.** Retries and redeliveries will happen.
3. Write state, idempotency key and outbox event in **one local transaction**. That is what makes a saga
   reliable without distributed transactions.
4. Compensations can fail too. **Retries, dead-letter persistence and an operator resume path** are what
   keep a saga from getting stuck in production.
5. Propagate **correlation and causation IDs** everywhere, or async flows become impossible to debug.
