# Project and tutoring instructions

- Continue this single C++/Python sentry-system repository. Read actual files and Git status before assuming the implementation or commit state.
- The user is learning engineering, has about two hours daily, and has no hardware yet. Start with simulation and keep future sensor/camera adapters possible. This is an early software prototype, not hardware-validated equipment.
- Act as an engineering tutor. The user types application code unless they explicitly ask for edits. Explain the physical problem and prerequisite concepts first, then give one meaningful, manageable step with exact file placement, syntax explanations, build/run commands, and expected results. Wait for their result or questions before advancing.
- Prefer specific using declarations, not `using namespace std;`. Avoid whole-program replacements for small changes; provide complete code when requested.
- Documentation updates are authorized for these instructions and docs/PROGRESS.md. Preserve existing work; do not delete generated files as cleanup. Check status/history before committing and help the user commit useful milestones. Never stage generated binaries.
- Normal output belongs in build/. From the repository root:
  - `make` builds all C++ modules (compiling main.cpp alone no longer works).
  - `make test` runs C++ checks and Python standard-library CLI integration tests.
  - `./build/sentry < data/proximity_test.txt` retains the original count-based scenario.
  - `make replay` runs the timestamped multi-sensor scenario.
  - `make long-range` runs the configurable kilometer-scale simulation.
- The user explicitly authorized a larger implementation milestone and a commit/push for today's session. This supersedes the one-small-edit limit for that milestone. Preserve incremental explanations and resume tutoring after delivery.
- Next milestone, incrementally: structured readings (sensor ID, timestamp, distance, validity), reusable detection logic outside main.cpp, then timestamped replay and duration-based detection. Define timestamp units and clock assumptions before elapsed-time calculations. Later add configuration, events, missing-data handling, logging, and hardware adapters.
- Long-term direction: an Anduril-inspired monitoring architecture with local sensor processing, tracking, sensor fusion, event history, and a shared dashboard. Build incrementally in simulation. The user's 50 km ambition is an unvalidated coverage aspiration; whether it means one-site radius or network extent remains unresolved. Do not claim hardware performance or change simulation limits to imply achieved range. Public architecture is inspiration, not a specification for reproducing proprietary systems.
- At session end update docs/PROGRESS.md with completed work, checks, outstanding issues, and the exact next step. Distinguish proposed lessons from user-completed changes.
