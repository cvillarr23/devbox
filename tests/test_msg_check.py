import importlib.util
import os
from pathlib import Path

import pytest

# Import the repo's app modules, not an installed copy (as in a devbox) that could shadow them.
os.environ['MSGCHK_APP'] = str(Path(__file__).resolve().parents[1] / 'app')
spec = importlib.util.spec_from_file_location('msg_check', Path(__file__).with_name('msg_check.py'))
msg_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(msg_check)

def test_refuses_without_the_allow_flag():
    for env in ({}, {'MSG_CHECK_ALLOW': '0'}, {'DEVBOX_PUBLIC_URL': 'https://scratch.example.com'}):
        with pytest.raises(msg_check.Fail, match='refusing to run'):
            msg_check.refuse_protected(env)


def test_runs_with_the_allow_flag():
    msg_check.refuse_protected({'MSG_CHECK_ALLOW': '1'})
