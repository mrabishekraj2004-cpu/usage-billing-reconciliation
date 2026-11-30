import json
from urllib.request import Request

import pytest

from sdks.python.usage_billing import BillingAPIError, UsageBillingClient


class FakeResponse:
    status = 202

    def __init__(self,payload):
        self.payload=json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self,*args):
        return False

    def read(self):
        return self.payload


def test_sdk_keeps_explicit_idempotency_and_never_retries():
    calls=[]
    def opener(request,timeout):
        calls.append((request,timeout))
        return FakeResponse({"job":{"job_id":"j1","status":"queued"}})
    client=UsageBillingClient("http://127.0.0.1:8000/","token",opener=opener)
    result=client.create_import_job(kind="event",records=[{"event_pk":"e1"}],idempotency_key="batch-1")
    assert result["job"]["job_id"]=="j1"
    request,timeout=calls[0]
    assert isinstance(request,Request)
    assert request.get_header("Authorization")=="Bearer token"
    assert request.get_header("Idempotency-key")=="batch-1"
    assert timeout==10
    assert len(calls)==1


def test_sdk_requires_idempotency_and_refresh_hash_for_decision():
    client=UsageBillingClient("https://api.example.test","token",opener=lambda *_a,**_k:FakeResponse({}))
    with pytest.raises(ValueError):
        client.create_import_job(kind="event",records=[],idempotency_key="")
    with pytest.raises(ValueError):
        client.decide_proposal(proposal_id="p1",decision="approve",request_key="rk",expected_proposal_hash="")
    with pytest.raises(ValueError):
        client.list_jobs(limit=101)
