"""The devbox release, below every package so the store can name it too."""
import json

from devbox.paths import APP_ROOT


def version():
    """The devbox release this code belongs to, from the plugin manifest.

    The manifest sits in ../plugins in the image and next to this file in the helper bundle.
    """
    for base in (APP_ROOT, APP_ROOT.parent):
        try:
            return json.loads((base / 'plugins/devbox/.claude-plugin/plugin.json').read_text())['version']
        except (OSError, ValueError, KeyError):
            continue
    return 'unknown'
