import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_image_points_playwright_mcp_at_sandbox_free_config():
    env = re.search(r'^ENV (.+)$', (ROOT / 'Dockerfile').read_text(), re.M).group(1)
    assert 'PLAYWRIGHT_MCP_SANDBOX=false' in env
    path = re.search(r'PLAYWRIGHT_MCP_CONFIG=(\S+)', env).group(1)
    config = json.loads((ROOT / path.replace('/opt/devbox/', '')).read_text())
    options = config['browser']['launchOptions']
    assert options['channel'] == 'chrome' and options['headless'] is True
    assert '--disable-dev-shm-usage' in options['args']
