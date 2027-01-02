"""A busy rate limit is not a broken source: how the fetchers of the release
automation read GitHub and other servers (bootc/upgrade/github_api.py,
fetch-upstream.py and the scripts of watch-facts). No test really sleeps."""

import http.server
import json
import os
import subprocess
import sys
import threading

import pytest

from planner import UPGRADE, run
from test_fetch_changes import load as load_changes
from test_fetch_upstream import load as load_upstream

NOW = 1_800_000_000


@pytest.fixture
def clock(monkeypatch):
    """The sleeps; time moves with them and only with them."""
    monkeypatch.syspath_prepend(UPGRADE)
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    monkeypatch.delenv("RATE_LIMIT_NOTE", raising=False)
    sleeps = []
    import github_api
    monkeypatch.setattr(github_api.time, "sleep", sleeps.append)
    monkeypatch.setattr(github_api.time, "time", lambda: NOW + sum(sleeps))
    monkeypatch.setattr(github_api, "patience", github_api.Patience())
    return sleeps


# --- fetch-upstream.py, against a real server on this host ------------------------
class Server:
    """Answers with ``answers``, {path: [(status, headers, body), ...]}; the
    last one repeats. seen: [(path, Authorization)]."""

    def __init__(self, answers):
        self.answers, self.seen = answers, []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                owner.seen.append((self.path, self.headers.get("Authorization")))
                left = owner.answers[self.path]
                status, headers, body = left.pop(0) if len(left) > 1 else left[0]
                self.send_response(status)
                for name, value in dict(headers, **{"Content-Length": len(body)}).items():
                    self.send_header(name, str(value))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.http.server_port
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def serve():
    servers = []

    def start(answers):
        servers.append(Server(answers))
        return servers[-1]
    yield start
    for server in servers:
        server.http.shutdown()
        server.http.server_close()


OK = (200, {}, b"[]")
PRIMARY = {"X-RateLimit-Remaining": 0, "X-RateLimit-Reset": NOW + 90}


def test_the_token_follows_a_repository_that_moved_and_no_other_host(clock, serve, monkeypatch):
    # GitHub redirects a renamed repository: without the token the new request
    # counts against the 60 an hour of the runner's address
    monkeypatch.setenv("GH_TOKEN", "t0ken")
    other = serve({"/file": [OK]})
    api = serve({"/repos/old/x": [(301, {"Location": "/repositories/1"}, b"")],
                 "/repositories/1": [OK],
                 "/repos/away": [(302, {"Location": other.url + "/file"}, b"")]})
    upstream = load_upstream()
    monkeypatch.setattr(upstream, "GITHUB_API", api.url)
    assert upstream.get(api.url + "/repos/old/x") == b"[]"
    assert api.seen == [("/repos/old/x", "Bearer t0ken"), ("/repositories/1", "Bearer t0ken")]
    upstream.get(api.url + "/repos/away")
    assert other.seen == [("/file", None)]


@pytest.mark.parametrize("status, headers, body, waited", [
    (403, PRIMARY, b"{}", 91),                              # to the second after the reset
    (429, PRIMARY, b"{}", 91),
    (403, {"Retry-After": 30, "X-RateLimit-Remaining": 4000}, b"{}", 30),
    (429, {"Retry-After": 30}, b"", 30),                    # a registry
    (429, {}, b"", 60),
    (403, {}, b'{"message": "You have exceeded a secondary rate limit"}', 60),
])
def test_a_rate_limit_is_waited_out(clock, serve, status, headers, body, waited):
    server = serve({"/x": [(status, headers, body), OK]})
    assert load_upstream().get(server.url + "/x") == b"[]"
    assert clock == [waited]


# --- chart-facts.sh: the sources of a manifest component ---------------------------
def fetch_sources(tmp_path, *renders):
    """{file: text} that chart-facts.sh leaves, and its exit code."""
    plan, facts = tmp_path / "plan.json", tmp_path / "facts"
    plan.write_text(json.dumps({"renders": [
        {"id": name, "component": name, "version": "v1.0.0", "urls": urls}
        for name, urls in renders]}))
    env = {name: value for name, value in os.environ.items() if name != "RUNNER_TEMP"}
    proc = subprocess.run(["bash", os.path.join(UPGRADE, "chart-facts.sh"), plan, facts],
                          env=dict(env, GH_TOKEN="t0ken"), capture_output=True, text=True,
                          check=False)
    return {str(path.relative_to(facts)): path.read_text()
            for path in facts.rglob("*") if path.is_file()}, proc


def test_the_sources_are_fetched_through_redirects_and_a_rate_limit(serve, tmp_path):
    # GitHub sends a release's file from another host, raw files answer 429
    cdn = serve({"/file?sig=a%2Bb": [(200, {}, b"kind: A")]})
    github = serve({"/a.yaml": [(302, {"Location": cdn.url + "/file?sig=a%2Bb"}, b"")],
                    "/b.yaml": [(429, {"Retry-After": 0}, b""), (200, {}, b"kind: B\n")]})
    files, proc = fetch_sources(
        tmp_path, ("raw", [github.url + "/a.yaml", github.url + "/b.yaml"]), ("none", []))
    assert proc.returncode == 0, proc.stderr
    assert files == {"raw/source-0.yaml": "kind: A", "raw/source-1.yaml": "kind: B\n"}
    assert {token for _, token in cdn.seen + github.seen} == {None}


def test_a_source_that_fails_leaves_a_gap_and_does_not_stop_the_others(serve, tmp_path):
    server = serve({"/a": [(404, {}, b"Not Found")], "/b": [(200, {}, b"kind: B")],
                    "/c": [(200, {}, b"kind: C")]})
    files, proc = fetch_sources(tmp_path, ("one", [server.url + "/a", server.url + "/b"]),
                                ("two", [server.url + "/c"]))
    assert proc.returncode == 1
    assert files == {"one/source-1.yaml": "kind: B", "two/source-0.yaml": "kind: C"}
    assert "HTTP 404" in proc.stderr and "Traceback" not in proc.stderr


def test_a_403_that_is_no_rate_limit_fails_at_once(clock, serve):
    server = serve({"/x": [(403, {"X-RateLimit-Remaining": 4000}, b"forbidden")]})
    found = load_upstream().fetch_all({"helm:%s/x#c" % server.url: []}, lambda url, headers=None:
                                      load_upstream().get(server.url + "/x"))
    assert [entry["error"] for entry in found.values()] == ["HTTP 403"] and clock == []


@pytest.mark.parametrize("headers", [
    {"X-RateLimit-Remaining": 0, "X-RateLimit-Reset": NOW + 2400},      # too long: not at all
    {"Retry-After": 70},                                                # again and again
])
def test_the_wait_has_an_end_and_the_reason_says_rate_limit(clock, serve, headers):
    server = serve({"/x": [(403, headers, b"{}")]})
    upstream = load_upstream()
    found = upstream.fetch_all({"github:a/b": [], "github:a/c": []},
                               lambda url, headers=None: upstream.get(server.url + "/x"))
    for entry in found.values():
        assert "rate limit" in entry["error"] and "not a broken source" in entry["error"]
    assert sum(clock) <= 300        # for all sources together


# --- gh api, for the other fetchers -------------------------------------------------
@pytest.fixture
def gh(tmp_path, monkeypatch):
    """A `gh` that gives ``answers`` one after the other; the last repeats."""
    tool = tmp_path / "bin" / "gh"
    tool.parent.mkdir()
    tool.write_text("""#!%s
import json, os, sys
path = %r
state = json.load(open(path))
state["calls"].append(sys.argv[1:])
status, headers, body = state["answers"].pop(0) if len(state["answers"]) > 1 else state["answers"][0]
json.dump(state, open(path, "w"))
if status:
    sys.stdout.write("HTTP/2.0 %%d x\\r\\n" %% status)
    sys.stdout.write("".join("%%s: %%s\\r\\n" %% pair for pair in headers.items()) + "\\r\\n" + body)
sys.exit(0 if status == 200 else 1)
""" % (sys.executable, str(tmp_path / "gh.json")))
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (tool.parent, os.environ["PATH"]))

    def answer(*answers):
        (tmp_path / "gh.json").write_text(json.dumps({"calls": [], "answers": answers}))
        return lambda: json.loads((tmp_path / "gh.json").read_text())["calls"]
    return answer


FAR = [403, {"X-Ratelimit-Remaining": 0, "X-Ratelimit-Reset": 4_000_000_000}, "{}"]


def test_gh_waits_for_the_reset_and_gives_the_body(clock, gh):
    calls = gh([403, {"X-Ratelimit-Remaining": 0, "X-Ratelimit-Reset": NOW + 20}, "{}"],
               [200, {"Etag": "x"}, '{"a":\n\n1}'])
    import github_api
    assert json.loads(github_api.gh_api("repos/x")) == {"a": 1}
    assert clock == [21] and calls() == [["api", "--include", "repos/x"]] * 2


@pytest.mark.parametrize("status, tries", [(404, 1), (502, 3), (0, 3)])
def test_gh_tries_again_only_what_can_pass(clock, gh, status, tries):
    calls = gh([status, {}, ""])
    import github_api
    with pytest.raises(github_api.ApiError):
        github_api.gh_api("repos/x")
    assert len(calls()) == tries


def test_the_scripts_of_one_job_share_the_wait(clock, gh, monkeypatch, tmp_path):
    # each script is a process: five of them must not wait five times
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    gh([429, {"Retry-After": 100}, ""])
    import github_api
    for _ in range(3):
        with pytest.raises(github_api.RateLimited):
            github_api.gh_api("repos/x", github_api.Patience())
    assert sum(clock) <= 300


@pytest.mark.parametrize("script, facts, check", [
    ("last-runs.sh", ["last-runs-watch.json", "last-runs-cluster.json", "last-runs-node.json",
                     "last-runs-promotion.json"],
     "last run"),
    ("classify.sh", ["classify-cluster.json", "classify-node.json", "classify-pre-reboot.json"],
     "would ship"),
    ("manifests.sh", ["manifests.json"], "manifests"),
])
def test_a_fact_that_the_limit_kept_away_says_so(tmp_path, gh, monkeypatch, script, facts, check):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    gh(FAR)
    out = tmp_path / "facts"
    out.mkdir()
    proc = subprocess.run(["bash", os.path.join(UPGRADE, "watch-facts", script), out],
                          capture_output=True, text=True, check=False, timeout=60)
    assert proc.returncode == 1 and "rate limit" in proc.stderr
    assert sorted(path.name for path in out.iterdir()) == sorted(f + ".rate-limit" for f in facts)
    text = run("watch", "--today", "2026-12-22", "--facts", out).stdout
    lines = [line for line in text.splitlines() if "could not check" in line and facts[-1] in line]
    lines += [line for line in text.splitlines() if "could not check" in line and facts[0] in line]
    assert lines and all("rate limit" in line for line in lines), text


def test_a_dry_run_of_the_cluster_track_does_not_count_as_its_last_run(tmp_path, gh, monkeypatch):
    # nobody would hear that the track stopped
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    rows = [{"created_at": day + "T06:17:00Z", "event": "workflow_dispatch", "conclusion": "success",
             "display_title": title} for day, title in (
                 ("2026-12-22", "Cluster track, dry run"),
                 # nor does one that took only what a person asked for
                 ("2026-12-22", "Cluster track, a person asked for hangar"),
                 ("2026-12-21", "Cluster track"), ("2026-12-07", None))]
    gh([200, {}, json.dumps({"workflow_runs": rows})])
    out = tmp_path / "facts"
    out.mkdir()
    subprocess.run(["bash", os.path.join(UPGRADE, "watch-facts", "last-runs.sh"), out], check=True,
                   capture_output=True, timeout=60)
    assert json.loads((out / "last-runs-cluster.json").read_text())["runs"] == [
        {key: row[key] for key in ("created_at", "event", "conclusion")} for row in rows[2:]]


def test_a_fact_of_an_earlier_run_does_not_outlive_a_failed_fetch(tmp_path, gh, monkeypatch):
    # an old answer would say that a cluster patch may be cut
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    gh([404, {}, "{}"])
    out = tmp_path / "facts"
    out.mkdir()
    for name in ("cluster", "node", "pre-reboot"):
        (out / ("classify-%s.json" % name)).write_text('{"since": "v2.7.6", "changes": []}')
    (out / "holds.json").write_text("{}")
    proc = subprocess.run(["bash", os.path.join(UPGRADE, "watch-facts", "classify.sh"), out],
                          capture_output=True, text=True, check=False, timeout=60)
    assert proc.returncode == 1
    assert [path.name for path in out.iterdir()] == ["holds.json"]
    assert run("classify", "--track", "cluster", "--today", "2026-12-22",
               "--facts", out).returncode == 1


def test_fetch_changes_says_rate_limit(clock, gh, monkeypatch, tmp_path, capsys):
    gh(FAR)
    fetch_changes = load_changes()
    monkeypatch.setattr(fetch_changes, "fetch", lambda repo, tag, pulls_of: pulls_of("c" * 40))
    monkeypatch.setattr(sys, "argv", ["fetch-changes.py", "v1.0.0"])
    monkeypatch.setenv("RATE_LIMIT_NOTE", str(tmp_path / "note"))
    assert fetch_changes.main() == 1
    printed = capsys.readouterr()
    assert printed.out == "" and "rate limit" in printed.err
    assert (tmp_path / "note").exists() and clock == []
