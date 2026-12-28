"""What a provider's key has spent: the request, its reply's parser and the UTC windows, shared by the gateway
(provider_spend, which fetches with aiohttp) and a remote target's helper (fetch, below), which reads the spend of
a key only its own OpenBao or Vault login can read. Standard library only: it is part of the helper bundle and
runs on Python 3.10.

OpenRouter alone so far: GET /api/v1/key with the ordinary key. Its windows start at 00:00 UTC, weeks on Monday.
"""
import datetime
import http.client
import json
import math
import urllib.error
import urllib.request
from urllib.parse import urlsplit

TIMEOUT = 10  # seconds one read may take in all
MAX_REPLY = 1_000_000  # bytes
PERIODS = ('daily', 'weekly', 'monthly')


def key_url(base):
    parts = urlsplit(base)
    return '%s://%s/api/v1/key' % (parts.scheme, parts.netloc)


def parse(reply):
    """{usage: {daily, weekly, monthly}, key_limit: {limit, remaining, reset} or None} in USD, from the reply's
    JSON. KEY_LIMIT is the limit set on the key at the provider."""
    data = reply.get('data') if isinstance(reply, dict) else None
    if not isinstance(data, dict):
        raise ValueError('the reply has no key data')
    usage = {period: _amount(data.get('usage_' + period)) for period in PERIODS}
    missing = [period for period in PERIODS if usage[period] is None]
    if missing:
        raise ValueError('the reply has no usage_%s' % missing[0])
    return {'usage': usage, 'key_limit': _key_limit(data)}


def _key_limit(data):
    limit = _amount(data.get('limit'))
    if limit is None:
        return None
    reset = data.get('limit_reset')
    return {'limit': limit, 'remaining': _amount(data.get('limit_remaining')), 'reset': reset if reset in PERIODS else None}


def _amount(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return max(0, value)


def window(period, now):
    """(start, end) of the PERIOD that NOW falls in, all in epoch seconds."""
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == 'daily':
        start, end = day, day + datetime.timedelta(days=1)
    elif period == 'weekly':
        start = day - datetime.timedelta(days=day.weekday())
        end = start + datetime.timedelta(days=7)
    else:
        start = day.replace(day=1)
        end = (start + datetime.timedelta(days=32)).replace(day=1)
    return int(start.timestamp()), int(end.timestamp())


def fetch(base, key, timeout=TIMEOUT):
    """The `provider-spend` helper operation: {spend} as parse gives it, or {error}. No error holds the key or a
    reply's text."""
    try:
        return {'spend': parse(_get_json(key_url(base), key, timeout))}
    except urllib.error.HTTPError as exc:
        return {'error': "HTTP %d with the provider's key" % exc.code}
    except (OSError, ValueError, http.client.HTTPException) as exc:
        # The type only: a header urllib can't encode is quoted in the message, key and all.
        reason = getattr(exc, 'reason', None)
        kind = type(reason if isinstance(reason, BaseException) else exc).__name__
        return {'error': 'could not read %s (%s)' % (urlsplit(base).netloc, kind)}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would carry the Authorization header to wherever a redirect points."""

    def redirect_request(self, *args):
        return None


def _get_json(url, key, timeout):
    request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + key})
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
        data = response.read(MAX_REPLY + 1)
    if len(data) > MAX_REPLY:
        raise ValueError('the reply is too large')
    return json.loads(data)
