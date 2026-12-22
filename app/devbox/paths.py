"""Where devbox's own files are, for code inside the package."""
from pathlib import Path

# app/ in a checkout or the image, and the bundle root (~/.local/share/devbox) on a remote target:
# the directory that holds the launchers, devbox-status, web/ and, in the bundle, layout.kdl and bin/.
APP_ROOT = Path(__file__).resolve().parent.parent
