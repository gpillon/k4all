"""The guard of conftest.py: a unit test runs no command that needs a network."""

import http.server
import subprocess
import threading

import pytest

from conftest import NETWORK_COMMANDS


def sh(script):
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)


@pytest.mark.parametrize("command", NETWORK_COMMANDS)
def test_a_command_without_a_stand_in_fails_and_is_written_down(tmp_path, command):
    proc = sh("%s pull https://example.com/x" % command)
    assert proc.returncode == 127 and "no stand-in" in proc.stderr
    log = tmp_path / "calls-without-a-stand-in"
    assert log.read_text() == "%s pull https://example.com/x\n" % command
    log.unlink()        # or this test is red, as every other one would be


def test_a_server_of_the_test_itself_can_be_asked():
    with http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        proc = sh("curl -s -o /dev/null -w '%%{http_code}' http://127.0.0.1:%d/none" % server.server_port)
    assert proc.stdout == "404", proc.stderr
