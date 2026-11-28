import importlib.util
import os
from pathlib import Path

import pytest

# Import the repo's app modules, not an installed copy (as in a devbox) that could shadow them.
os.environ['MSGCHK_APP'] = str(Path(__file__).resolve().parents[1] / 'app')
spec = importlib.util.spec_from_file_location('msg_check', Path(__file__).with_name('msg_check.py'))
msg_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(msg_check)


@pytest.mark.parametrize('url', ['https://devbox.roo-net.cc', 'https://devbox-next.roo-net.cc/'])
def test_refuses_the_user_instances(url):
    with pytest.raises(msg_check.Fail, match='refusing to run'):
        msg_check.refuse_protected({'DEVBOX_PUBLIC_URL': url})


def test_allows_devbox_dev_unset_url_and_the_override():
    msg_check.refuse_protected({'DEVBOX_PUBLIC_URL': 'https://devbox-dev.roo-net.cc'})
    msg_check.refuse_protected({})
    msg_check.refuse_protected({'DEVBOX_PUBLIC_URL': 'https://devbox.roo-net.cc', 'MSG_CHECK_ALLOW': '1'})
