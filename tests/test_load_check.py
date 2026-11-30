"""The load smoke is restricted to an explicit local loopback service."""
import pytest

from scripts.load_check import local_api_base


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1:8000",
        "http://api.example.test",
        "http://user:secret@127.0.0.1:8000",
        "http://127.0.0.1:8000/path",
        "http://127.0.0.1:8000/?token=secret",
    ],
)
def test_load_smoke_rejects_nonlocal_or_credential_bearing_targets(value):
    with pytest.raises(ValueError, match="local loopback"):
        local_api_base(value)


def test_load_smoke_accepts_local_loopback_http_only():
    assert local_api_base("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    assert local_api_base("http://localhost:8000") == "http://localhost:8000"
