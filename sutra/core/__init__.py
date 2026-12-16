"""Sutra contracts: the single source of truth shared by every area.

Only the orchestrator edits this package. Other threads request changes.
"""

from sutra.core import api, documents, domain, events, protocols, settings, tools, views

__all__ = ["api", "documents", "domain", "events", "protocols", "settings", "tools", "views"]
