"""Which model `--model auto` picks: the filters, the limits, and what it says when none fits."""
import sys
import time
from pathlib import Path

import pytest

from devbox.runtime import model_choice, model_sources

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'fixtures/provider'))
import mock_models  # noqa: E402
from mock_models import rated  # noqa: E402


def choose(*entries, account=None, **config):
    """The choice for an account that can use every one of ENTRIES, or what ACCOUNT says."""
    listed = {'models': model_sources.openrouter({'data': list(entries)})}
    return model_choice.choose(listed, {'models': 'openrouter', **config}, account or {'ids': [m['id'] for m in entries]})


def ids(choice):
    return [c['id'] for c in choice['candidates']]


def day(offset):
    return time.strftime('%Y-%m-%d', time.gmtime(time.time() + offset * 86400))


def test_the_pick_is_the_dearest_model_that_scores_clearly_higher_than_the_cheaper_ones():
    choice = choose(*mock_models.OPENROUTER_RATED['data'])
    assert ids(choice) == ['acme/small', 'acme/same', 'acme/better'] and choice['pick'] == 'acme/better'
    assert [(c['worth'], c['pick']) for c in choice['candidates']] == [(True, False), (False, False), (True, True)]
    assert choice['candidates'][0] == {'id': 'acme/small', 'cost': 0.111, 'score': 46, 'context': 200000,
                                       'worth': True, 'pick': False}
    assert 'reason' not in choice and 'coding-agent index' in choice['score_source']


@pytest.mark.parametrize('dropped', [
    rated('acme/x', 60, supported_parameters=['temperature']), rated('acme/x', 60, endpoints=['/api/v1/batches']),
    rated('acme/x', None), rated('~acme/x', 60), rated('acme/x:free', 60), rated('acme/x:batch', 60), rated('acme/x:tee', 60),
    rated('acme/x', 60, (-1, -1, None)), rated('acme/x', 60, (0, 0, 0)), rated('acme/x', 60, expiration_date=day(3)),
    rated('acme/x', 60, expiration_date=day(-3)), rated('anthropic/x', 60), rated('acme/claude-like', 60)],
    ids=lambda m: m['id'])
def test_each_filter_leaves_a_model_out(dropped):
    choice = choose(rated('acme/kept', 46), dropped)
    assert ids(choice) == ['acme/kept'] and choice['pick'] == 'acme/kept'


def test_a_model_that_expires_later_is_kept():
    assert choose(rated('acme/x', 50, expiration_date=day(30)))['pick'] == 'acme/x'


def test_cached_input_pays_the_full_price_without_a_cache_price_and_nothing_at_zero():
    full, free = choose(rated('acme/x', 50, (0.05, 0, None)), rated('acme/y', 50, (0.05, 0, 0)))['candidates'][::-1]
    assert (full['id'], full['cost']) == ('acme/x', 0.25) and (free['id'], free['cost']) == ('acme/y', 0.025)


def test_the_limits_of_the_provider_replace_the_defaults():
    models = mock_models.OPENROUTER_RATED['data']
    assert choose(*models, auto_max_cost=0.15)['pick'] == 'acme/small'
    assert ids(choose(*models, auto_min_score=47)) == ['acme/same', 'acme/better']
    assert choose(*models, auto_min_gain=10)['pick'] == 'acme/small'
    assert [c['worth'] for c in choose(*models, auto_min_gain=0)['candidates']] == [True, True, True]
    assert choose(*models, auto_never=['acme/better'])['pick'] == 'acme/small'
    assert 'anthropic/claude-haiku-5.5' in ids(choose(*models, auto_claude=True))
    assert choose(auto_min_gain=0)['limits'] == {'max_cost': 0.5, 'min_score': 45, 'min_gain': 0, 'never': [], 'claude': False}


def test_a_dearer_model_with_the_same_score_is_never_worth_it():
    assert choose(rated('acme/a', 50), rated('acme/b', 50, (0.2, 0.8, 0.02)), auto_min_gain=0)['pick'] == 'acme/a'


@pytest.mark.parametrize('listed,config,reason', [
    ({'models': [], 'error': 'Could not read the model list: timed out'}, {}, 'timed out'),
    ({'models': model_sources.generic({'data': [{'id': 'm'}]})}, {}, 'no benchmark scores'),
    ({'models': [{'id': 'm', 'price_in': 1, 'price_out': 1, 'price_read': 1, 'context': 1}]}, {}, 'no benchmark scores'),
    ({'models': model_sources.openrouter({'data': [rated('m', 50)]})}, {'auto_max_cost': 0.05}, r'at most \$0.05 a ticket and scores at least 45'),
    ({'models': model_sources.openrouter({'data': [rated('m', 50)]})}, {'models': 'generic'}, 'no prices and scores')])
def test_no_pick_says_why(listed, config, reason):
    choice = model_choice.choose(listed, {'models': 'openrouter', **config}, {})
    assert (choice['pick'], choice['candidates']) == (None, [])
    pytest.raises(ValueError, _raise, choice['reason']).match(reason)


def _raise(text):
    raise ValueError(text)


def test_a_better_model_the_account_cannot_use_is_never_a_candidate():
    models = mock_models.OPENROUTER_RATED['data']
    choice = choose(*models, account={'ids': ['acme/small', 'acme/same']})
    assert (choice['pick'], ids(choice)) == ('acme/small', ['acme/small', 'acme/same'])


@pytest.mark.parametrize('account,limits,reason', [
    ({'error': 'HTTP 401'}, {}, 'could not read which models its account can use: HTTP 401'),
    ({'ids': []}, {}, "its account can't use any model within the limits"),
    ({'error': 'HTTP 401'}, {'auto_min_score': 99}, 'scores at least 99')])
def test_without_a_usable_model_the_reason_is_the_one_to_fix(account, limits, reason):
    choice = choose(*mock_models.OPENROUTER_RATED['data'], account=account, **limits)
    assert choice['pick'] is None and choice['candidates'] == [] and reason in choice['reason']
