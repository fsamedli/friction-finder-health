import pytest
from fastapi import HTTPException

from api import access_requests


def test_intake_limit_resets_without_persisting_peer_addresses(monkeypatch):
    window = access_requests.RequestWindow()
    monkeypatch.setattr(access_requests, "monotonic", lambda: 60)
    for _ in range(12):
        window.admit("local-test-peer")
    with pytest.raises(HTTPException) as hit:
        window.admit("local-test-peer")
    assert hit.value.status_code == 429 and hit.value.headers["Retry-After"] == "60"
    window.admit("another-peer")
    monkeypatch.setattr(access_requests, "monotonic", lambda: 120)
    window.admit("local-test-peer")
    assert window.counts == {"local-test-peer": 1}
