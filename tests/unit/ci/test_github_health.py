"""github_health: how the gateway's gh calls went, and which failures block CI waits."""
import asyncio

from devbox.ci import github_health

LOGGED_OUT = ("To get started with GitHub CLI, please run:  gh auth login\n"
              "Alternatively, populate the GH_TOKEN environment variable with a GitHub API authentication token.")


def test_failures_are_classified_by_whether_they_pass_by_themselves():
    assert github_health.classify(RuntimeError(LOGGED_OUT)) == {"kind": "auth", "reason": "not logged in"}
    refused = github_health.classify(RuntimeError("HTTP 401: Bad credentials (https://api.github.com/graphql)"))
    assert refused["kind"] == "auth" and refused["reason"].startswith("token refused: HTTP 401")
    assert github_health.classify(FileNotFoundError(2, "No such file", "gh"))["kind"] == "missing"
    assert github_health.classify(asyncio.TimeoutError()) == {"kind": "error", "reason": "TimeoutError"}
    assert github_health.classify(RuntimeError("HTTP 502: Bad Gateway")) == {"kind": "error", "reason": "HTTP 502: Bad Gateway"}
    assert github_health.classify(RuntimeError("GraphQL: Could not resolve to a Repository with the name 'o/x'.")) is None


def test_only_auth_and_a_missing_gh_block():
    assert github_health.blocked() is None
    github_health.note("api", RuntimeError("HTTP 502"))
    assert github_health.blocked() is None
    github_health.note("api", RuntimeError(LOGGED_OUT))
    assert "not logged in" in github_health.advice(github_health.blocked())
    github_health.note("api")
    assert github_health.blocked() is None
    github_health.note("api", FileNotFoundError(2, "No such file", "gh"))
    assert github_health.advice(github_health.blocked()) == "gh is not installed on the gateway"
    github_health.forget("api")
    assert github_health.blocked() is None and github_health.summary() == {}


def test_a_refused_token_says_to_log_in_again():
    github_health.note("api", RuntimeError("HTTP 401: Bad credentials"))
    assert github_health.advice(github_health.blocked()).startswith(
        "GitHub refused the gateway's gh token (HTTP 401: Bad credentials); log in again")


def test_a_line_is_logged_when_reads_start_failing_change_or_recover(capsys):
    github_health.note("api", now=1)
    github_health.note("api", RuntimeError(LOGGED_OUT), now=2)
    github_health.note("api", RuntimeError(LOGGED_OUT), now=3)
    github_health.note("api", RuntimeError("HTTP 502"), now=4)
    github_health.note("api", now=5)
    github_health.note("api", now=6)
    assert capsys.readouterr().err.splitlines() == [
        "github: api reads failing (auth): not logged in",
        "github: api reads failing (error): HTTP 502",
        "github: api reads work again"]
    assert github_health.summary()["api"] == {"ok": True, "kind": None, "reason": "", "since": 5, "at": 6}
