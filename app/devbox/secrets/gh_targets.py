"""The environments that receive the gateway's GitHub login, remembered so that a new login reaches them
again and a logout takes it away. Gateway only; holds environment names, never a token."""
import asyncio
import json
from pathlib import Path

from devbox.store import devbox_store as store


class GhTargets:
    def __init__(self):
        self.path = Path(store.state_dir()) / 'github-targets.json'
        # Held across every delivery and target logout, so a delivery cannot land after a logout.
        self.lock = asyncio.Lock()

    def names(self):
        try:
            names = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []

    def add(self, name):
        names = self.names()
        if name not in names:
            self._save(names + [name])

    def discard(self, name):
        names = self.names()
        if name in names:
            self._save([n for n in names if n != name])

    def _save(self, names):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(names))
        temporary.replace(self.path)
