import pytest

from billing.webhooks import (
    WebhookTargetError,
    signature_for,
    validate_webhook_target,
    verify_webhook_signature,
)


def test_webhook_signature_is_tenant_derived_and_tamper_evident():
    secret="test-only-"+("k"*40)
    body=b'{"amount_minor":-625,"type":"billing.adjustment.approved.v1"}'
    signature=signature_for(secret,"acct_demo","decision-1","1800000000",body)
    assert verify_webhook_signature(
        master_secret=secret,account_id="acct_demo",event_id="decision-1",
        timestamp="1800000000",body=body,signature=signature,
    )
    assert not verify_webhook_signature(
        master_secret=secret,account_id="acct_other",event_id="decision-1",
        timestamp="1800000000",body=body,signature=signature,
    )
    assert not verify_webhook_signature(
        master_secret=secret,account_id="acct_demo",event_id="decision-1",
        timestamp="1800000000",body=body+b" ",signature=signature,
    )


@pytest.mark.parametrize("target,hosts",[
    ("http://hooks.example.test/events",("hooks.example.test",)),
    ("https://private.example.test/events",("hooks.example.test",)),
    ("https://localhost/events",("localhost",)),
    ("https://user:pass@hooks.example.test/events",("hooks.example.test",)),
    ("https://hooks.example.test/events?next=https://elsewhere.test",("hooks.example.test",)),
    ("https://hooks.example.test:8443/events",("hooks.example.test",)),
    ("https://hooks.example.test:bad/events",("hooks.example.test",)),
])
def test_webhook_target_rejects_unsafe_or_unapproved_urls(target,hosts):
    with pytest.raises(WebhookTargetError):
        validate_webhook_target(target,hosts)


def test_webhook_target_requires_exact_allowlisted_host():
    parsed=validate_webhook_target("https://hooks.example.test/v1/events",("hooks.example.test",))
    assert parsed.scheme=="https"
    assert parsed.hostname=="hooks.example.test"
    with pytest.raises(WebhookTargetError):
        validate_webhook_target("https://sub.hooks.example.test/v1/events",("hooks.example.test",))
