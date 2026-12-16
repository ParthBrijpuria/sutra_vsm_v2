"""S2 file ownership: which operational unit may write where (Q37, Q37a).

Each operational unit owns its own unit folder. Extra claims (for example a shared
output file the parent assigns) are allowed when they don't overlap another unit's
claim. Paths are workspace-relative; ownership of a folder covers everything under it.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field


def _norm(path: str) -> str:
    p = path.replace("\\", "/").strip().rstrip("/")
    return posixpath.normpath(p) if p else "."


def _covers(owner_path: str, path: str) -> bool:
    return owner_path == "." or path == owner_path or path.startswith(owner_path + "/")


class OwnershipConflict(ValueError):
    def __init__(self, path: str, holder: str):
        self.path = path
        self.holder = holder
        super().__init__(f"{path!r} overlaps a path already owned by another unit")


@dataclass
class FileOwnership:
    _claims: dict[str, str] = field(default_factory=dict)  # normalised path -> unit id

    def claim(self, unit_id: str, path: str) -> None:
        p = _norm(path)
        for owned, holder in self._claims.items():
            if holder != unit_id and (_covers(owned, p) or _covers(p, owned)):
                raise OwnershipConflict(p, holder)
        self._claims[p] = unit_id

    def release(self, unit_id: str, path: str | None = None) -> None:
        """Release one claim, or every claim of the unit when path is None."""
        if path is None:
            self._claims = {p: u for p, u in self._claims.items() if u != unit_id}
        elif self._claims.get(_norm(path)) == unit_id:
            del self._claims[_norm(path)]

    def owner_of(self, path: str) -> str | None:
        """The unit owning the most specific claim covering `path`, if any."""
        p = _norm(path)
        best: tuple[int, str] | None = None
        for owned, holder in self._claims.items():
            if _covers(owned, p) and (best is None or len(owned) > best[0]):
                best = (len(owned), holder)
        return best[1] if best else None

    def can_write(self, unit_id: str, path: str) -> bool:
        """Only the holder of the most specific claim covering `path` may write it.

        Unclaimed paths belong to no operational unit (only the parent's S3 writes there)."""
        return self.owner_of(path) == unit_id

    def claims_of(self, unit_id: str) -> list[str]:
        return sorted(p for p, u in self._claims.items() if u == unit_id)
