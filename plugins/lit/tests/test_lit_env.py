"""lit's test environment (lit spec §10): every folder temporary, both no-network switches on, the socket guard."""
import os
import socket
from pathlib import Path

import pytest


def test_the_lit_folders_are_temporary_and_the_network_is_off():
    home = Path(os.environ["HOME"])
    for var in ("LIT_CONFIG_DIR", "LIT_DATA_DIR", "LIT_CACHE_DIR", "LIT_STATE_DIR"):
        assert Path(os.environ[var]).is_relative_to(home), var
    assert os.environ["LIT_NO_NETWORK"] == "1" and os.environ["KIT_NO_NETWORK"] == "1"
    for var in ("OPENALEX_API_KEY", "S2_API_KEY", "LIT_HOME", "LIT_PYTHON", "XDG_DATA_HOME"):
        assert var not in os.environ, var


def test_the_socket_guard_refuses_anything_but_loopback():
    with pytest.raises(OSError, match="a test tried to reach the network"):
        socket.getaddrinfo("api.openalex.org", 443)
    assert socket.getaddrinfo("127.0.0.1", 9)
