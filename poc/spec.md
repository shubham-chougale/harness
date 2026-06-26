# Freelance Rate Calculator

A FastAPI backend that helps freelancers calculate their optimal hourly rate
based on desired income, skills, experience, and market conditions.

---

## Milestone 1 — Repository Setup

Initialize the calculator project structure. The Code Agent must create:

- `pyproject.toml` with UV-managed dependencies:
  FastAPI, Pydantic v2, SQLAlchemy, Alembic, psycopg[binary], uvicorn
- Backend directory layout:
  ```
  src/
    __init__.py
    main.py
    core/
      __init__.py
      config.py
      constants.py
    schemas/
      __init__.py
    models/
      __init__.py
    services/
      __init__.py
    api/
      __init__.py
      routes/
        __init__.py
  tests/
    __init__.py
  alembic/
  ```
- `README.md` with project overview and setup instructions
- `AGENTS.md` (the harness injects this into the generated project)

### Acceptance Criteria
- All directories and `__init__.py` files exist
- `pyproject.toml` is valid and declares correct dependencies
- `README.md` exists with title and setup section
- Directory structure matches spec exactly

---

## Milestone 2 — Backend Engine

Implement the full FastAPI backend with calculation logic.

### Task: Core Config and Constants
File: `src/core/config.py` — Pydantic Settings loading from env vars.
File: `src/core/constants.py` — Default skill rates, experience multipliers, location multipliers.

### Task: Pydantic Schemas
File: `src/schemas/rate.py`

Request schema:
```python
class RateCalculationRequest(BaseModel):
    desired_income: float           # annual, must be > 0
    billable_hours_week: float      # 1–80
    working_weeks_year: float       # 1–52
    skill: str                      # required
    experience_level: str           # required
    location: str                   # required
```

Response schema:
```python
class RateCalculationResponse(BaseModel):
    hourly_rate: float
    day_rate: float
    weekly_rate: float
    monthly_retainer: float
    annual_projection: float
    monthly_projection: float
    project_estimates: dict[str, float]
```

### Task: Calculation Engine
File: `src/services/calculator_service.py`

Implement EXACTLY these formulas:
```python
annual_billable_hours = billable_hours_week * working_weeks_year
income_based_rate     = desired_income / annual_billable_hours
market_rate           = base_skill_rate * experience_multiplier * location_multiplier
recommended_rate      = (income_based_rate + market_rate) / 2
day_rate              = recommended_rate * 8
weekly_rate           = recommended_rate * 40
monthly_retainer      = weekly_rate * 4
annual_projection     = recommended_rate * annual_billable_hours
monthly_projection    = annual_projection / 12
small_project         = weekly_rate
medium_project        = monthly_retainer
large_project         = monthly_retainer * 3
```

### Task: API Routes
File: `src/api/routes/calculator.py`

Endpoints:
- `POST /calculate` — accepts RateCalculationRequest, returns RateCalculationResponse
- `GET /skills` — returns list of available skills
- `GET /experience-levels` — returns list of experience levels
- `GET /locations` — returns list of supported locations

### Task: FastAPI App Entry Point
File: `src/main.py` — mounts all routers, configures CORS, health check at `GET /health`

### Task: Alembic Setup
Initialize Alembic for future database migrations. `alembic.ini` + `alembic/env.py`.

### Task: Unit Tests
File: `tests/test_calculator.py`

Must test:
- Happy path calculation with known inputs/outputs
- Validation: desired_income <= 0 raises error
- Validation: billable_hours_week out of range raises error
- Validation: working_weeks_year out of range raises error
- Boundary values: billable_hours_week = 1 and 80
- All project estimate values are positive numbers

### Acceptance Criteria (Milestone 2)
- All API routes return correct response shapes
- Calculator service implements formulas exactly as specified
- All validations enforced (Pydantic + explicit checks)
- Tests cover all scenarios listed above and pass with `pytest`
- `uvicorn src.main:app` starts without errors
