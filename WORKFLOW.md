---
version: 1
project: internship-finder
default_provider: agy
protected_paths:
  - WORKFLOW.md
  - acceptance.json
knowledge:
  roots:
    - README.md
    - docs
  max_files: 6
  max_chars: 20000
task_checks:
  - id: compile-python
    command: ["uv", "run", "--locked", "python", "-m", "compileall", "-q", "internship_finder"]
    timeout_seconds: 60
    category: build
integration_checks:
  - id: full-pytest-suite
    command: ["uv", "run", "--locked", "pytest", "-q"]
    timeout_seconds: 180
    category: unit
limits:
  session_max_age_seconds: 1200
  checkpoint_grace_seconds: 60
  task_deadline_seconds: 2400
  max_rotations: 3
  max_repair_attempts: 2
  input_context_max_chars: 28000
prerequisite_authority:
  auto_approve_within_budget: false
  max_auto_added_tasks: 0
  affected_worker_policy: checkpoint_or_stop
acceptance_path: acceptance.json
---

# Internship Finder Engineering Policy

Work strictly inside your assigned isolated checkout and owned paths.
Do not modify protected policy files (`WORKFLOW.md`, `acceptance.json`).
Do not use the em dash character (U+2014); use a plain dash "-" instead.
Keep changes clean, minimal, well-tested, and compatible with both local server and static export modes.
