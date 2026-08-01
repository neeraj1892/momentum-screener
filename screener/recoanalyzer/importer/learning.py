"""Import memory: learned column mappings, ticker resolutions, aliases.

Persisted under the project state dir. High-confidence automatic
resolutions are remembered as "historical"; user confirmations are
remembered as "confirmed" (and win over everything). Users can inspect,
edit, and reset everything here — no hidden magic.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path


def _norm_name(s: str) -> str:
    s = str(s).strip().lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\b(ltd|limited|pvt|private|co|corp|corporation|inc)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class MappingStore:
    def __init__(self, path: str | Path | None = None, enabled: bool = True):
        from ...paths import STATE_DIR, resolve
        self.path = resolve(path) if path is not None \
            else STATE_DIR / "import_learning.json"
        self.enabled = enabled
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {"aliases": {}, "column_maps": {}}

    def _save(self) -> None:
        from ...paths import atomic_write_json
        atomic_write_json(self.path, self._data)

    # -- ticker aliases -------------------------------------------------------

    def lookup_alias(self, company_name: str) -> dict | None:
        """-> {"symbol": .., "source": "confirmed"|"historical"} or None."""
        if not self.enabled:
            return None
        return self._data["aliases"].get(_norm_name(company_name))

    def save_alias(self, company_name: str, symbol: str,
                   confirmed: bool = False) -> None:
        if not self.enabled:
            return
        key = _norm_name(company_name)
        with self._lock:
            existing = self._data["aliases"].get(key)
            if existing and existing["source"] == "confirmed" and not confirmed:
                return                       # never downgrade a confirmation
            self._data["aliases"][key] = {
                "symbol": symbol.upper(),
                "source": "confirmed" if confirmed else "historical",
            }
            self._save()

    # -- column maps per service ------------------------------------------------

    def column_map(self, service: str) -> dict[str, str]:
        if not self.enabled:
            return {}
        return dict(self._data["column_maps"].get(service.strip().lower(), {}))

    def save_column_map(self, service: str, header_to_field: dict[str, str]) -> None:
        if not self.enabled or not service:
            return
        with self._lock:
            key = service.strip().lower()
            merged = self._data["column_maps"].get(key, {})
            merged.update(header_to_field)
            self._data["column_maps"][key] = merged
            self._save()

    # -- management -----------------------------------------------------------

    def all_mappings(self) -> dict:
        return json.loads(json.dumps(self._data))

    def remove_alias(self, company_name: str) -> bool:
        with self._lock:
            removed = self._data["aliases"].pop(_norm_name(company_name),
                                                None) is not None
            if removed:
                self._save()
            return removed

    def reset(self) -> None:
        with self._lock:
            self._data = {"aliases": {}, "column_maps": {}}
            self._save()
