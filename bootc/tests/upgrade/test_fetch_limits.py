"""The real fetch of a cluster patch's manifest (Host.fetch with a limit):
it never reads more than the limit, and a redirect never leaves https. The
fake host of the other tests answers URLs from a table, so these two run
against the tool's own code: a web server on the loopback, and the redirect
handler by itself."""
import http.server
import threading
import urllib.error
import urllib.request

import pytest
from conftest import ku


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):       # noqa: N802  the name http.server calls
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", "/k4all-release.yaml")
            self.end_headers()
            return
        body = b"x" * 5000
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def served():
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % server.server_address[1]
    server.shutdown()
    server.server_close()


def test_the_fetch_reads_no_more_than_its_limit(served):
    host = ku.Host()
    url = served + "/k4all-release.yaml"
    assert host.fetch(url, 5, limit=5000) == b"x" * 5000
    with pytest.raises(ValueError, match="it is larger than 4999 bytes"):
        host.fetch(url, 5, limit=4999)
    # the other fetches of the tool are as they were
    assert host.fetch(url, 5) == b"x" * 5000


def test_a_redirect_that_stays_on_its_scheme_is_followed(served):
    assert ku.Host().fetch(served + "/moved", 5, limit=5000) == b"x" * 5000


@pytest.mark.parametrize("to", ["http://mirror.example/k4all-release.yaml",
                                "ftp://mirror.example/k4all-release.yaml",
                                "HTTP://mirror.example/k4all-release.yaml"])
def test_a_redirect_never_leaves_https(to):
    request = urllib.request.Request("https://github.example/k4all-release.yaml")
    with pytest.raises(urllib.error.HTTPError) as refused:
        ku.HttpsStays().redirect_request(request, None, 302, "Found", {}, to)
    assert "a redirect from https to" in str(refused.value)


@pytest.mark.parametrize("was, to", [
    ("https://github.example/a", "https://objects.example/b"),
    ("HTTPS://github.example/a", "https://objects.example/b"),
    ("http://10.0.2.2:8000/a", "http://10.0.2.2:8000/b"),
])
def test_other_redirects_are_followed_as_before(was, to):
    request = urllib.request.Request(was)
    followed = ku.HttpsStays().redirect_request(request, None, 302, "Found",
                                                {}, to)
    assert followed.full_url == to
