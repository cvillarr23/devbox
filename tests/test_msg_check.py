import importlib.util
import os
from pathlib import Path

import pytest

# Import the repo's app modules, not an installed copy (as in a devbox) that could shadow them.
os.environ['MSGCHK_APP'] = str(Path(__file__).resolve().parents[1] / 'app')
spec = importlib.util.spec_from_file_location('msg_check', Path(__file__).with_name('msg_check.py'))
msg_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(msg_check)

PROTECTED = 'devbox.example.com, other.example.com'


@pytest.mark.parametrize('url', ['https://devbox.example.com', 'https://other.example.com/'])
def test_refuses_protected_hosts(url):
    with pytest.raises(msg_check.Fail, match='refusing to run'):
        msg_check.refuse_protected({'DEVBOX_PUBLIC_URL': url, 'MSG_CHECK_PROTECTED_HOSTS': PROTECTED})


def test_allows_other_hosts_unset_url_unset_list_and_the_override():
    msg_check.refuse_protected({'DEVBOX_PUBLIC_URL': 'https://scratch.example.com', 'MSG_CHECK_PROTECTED_HOSTS': PROTECTED})
    msg_check.refuse_protected({'MSG_CHECK_PROTECTED_HOSTS': PROTECTED})
    msg_check.refuse_protected({'DEVBOX_PUBLIC_URL': 'https://devbox.example.com'})
    msg_check.refuse_protected({'DEVBOX_PUBLIC_URL': 'https://devbox.example.com',
                                'MSG_CHECK_PROTECTED_HOSTS': PROTECTED, 'MSG_CHECK_ALLOW': '1'})
