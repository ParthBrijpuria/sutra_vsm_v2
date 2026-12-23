"""The library: what earlier projects made, how, and what went wrong, shared by every project on this machine.

Stored under Sutra's home (`<home>/library/`): `library.db` (SQLite) plus a copy of each item's files. Nothing here
is part of a project's event log; what a project took from the library is recorded there (`S4Analysis.reuse` and the
attached files), so a project replays the same whatever happens to the library later.

- `harvest`: a finished project's events and files -> items (code only, no LLM call)
- `match`: is an item close to a goal? (code only)
- `store`: SQLite, full-text search and the files
- `offer`: S4's "What we already have" section, its decisions, and the copies into the new project's inputs/
- `outcomes`: what each unit of a finished run was estimated, given and used, and how it ended (from its events)
- `service`: follows the live events, and holds the on/off setting
- `api`: the /api/library routes
"""

from sutra.library.service import Library

__all__ = ["Library"]
