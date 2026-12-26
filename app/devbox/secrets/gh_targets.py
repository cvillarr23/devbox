"""The environments that receive the gateway's GitHub login, remembered so that a new login reaches them
again and a logout takes it away. Gateway only. Each entry is an environment name and the host or cluster it
named when the login was delivered, never a token."""
import asyncio
import json
from pathlib import Path

from devbox.store import devbox_store as store


class GhTargets:
    def __init__(self):
        self.path = Path(store.state_dir()) / 'github-targets.json'
        # Held across every delivery and target logout, so a delivery cannot land after a logout.
        self.lock = asyncio.Lock()

    def entries(self):
        """[{name, target}]; one name has several when it was delivered to before and after a retarget."""
        try:
            entries = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [e for e in entries if _valid(e)] if isinstance(entries, list) else []

    def add(self, name, target):
        entries, entry = self.entries(), {'name': name, 'target': target}
        if entry not in entries:
            self._save(entries + [entry])

    def discard(self, name, target):
        entries, entry = self.entries(), {'name': name, 'target': target}
        if entry in entries:
            self._save([e for e in entries if e != entry])

    def _save(self, entries):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(entries))
        temporary.replace(self.path)


def _valid(entry):
    return isinstance(entry, dict) and isinstance(entry.get('name'), str) and isinstance(entry.get('target'), dict)
