from datetime import datetime, timezone

import pytest

from billing.pricing import calculate_price_minor, normalize_rate_terms


def test_unit_tiered_and_volume_prices_round_once():
    assert calculate_price_minor("2.5", "1.2345") == 309
    assert calculate_price_minor("150", "0", pricing_model="tiered", pricing_terms={
        "tiers": [
            {"up_to_quantity": "100", "unit_rate": "0.10"},
            {"up_to_quantity": None, "unit_rate": "0.05"},
        ],
    }) == 1250
    assert calculate_price_minor("150", "0", pricing_model="volume", pricing_terms={
        "bands": [
            {"min_quantity": "0", "unit_rate": "0.10"},
            {"min_quantity": "100", "unit_rate": "0.05"},
        ],
    }) == 750


def test_allowance_package_and_commitment():
    assert calculate_price_minor("150", "0.05", pricing_model="allowance", pricing_terms={
        "included_quantity": "100",
    }) == 250
    assert calculate_price_minor("11", "0", pricing_model="package", pricing_terms={
        "package_size": "5", "package_rate": "2.25",
    }) == 675
    assert calculate_price_minor("10", "0.25", pricing_model="commitment", pricing_terms={
        "commitment_minor": 500,
    }) == 500


def test_discount_and_credit_are_applied_before_final_rounding():
    assert calculate_price_minor("10", "1", pricing_terms={
        "discount_percent": "12.5", "credit_minor": 175,
    }) == 700


def test_period_fee_prorates_using_half_open_intervals():
    context = {
        "period_start": datetime(2026, 7, 1, tzinfo=timezone.utc),
        "period_end": datetime(2026, 8, 1, tzinfo=timezone.utc),
        "active_from": datetime(2026, 7, 16, tzinfo=timezone.utc),
        "active_to": datetime(2026, 8, 1, tzinfo=timezone.utc),
    }
    assert calculate_price_minor("1", "0", pricing_terms={"period_fee_minor": 3100}, context=context) == 1600


def test_currency_minor_units_follow_currency_exponent():
    assert calculate_price_minor("1.5", "1", currency="JPY") == 2
    assert calculate_price_minor("1", "1.2345", currency="BHD") == 1235
    assert calculate_price_minor("1", "1.2345", currency="EUR") == 123


@pytest.mark.parametrize("quantity,rate", [(1.0, "1"), ("1", 1.0)])
def test_binary_float_inputs_are_rejected(quantity, rate):
    with pytest.raises(ValueError, match="float"):
        calculate_price_minor(quantity, rate)


def test_unknown_currency_and_unsupported_version_fail_closed():
    with pytest.raises(ValueError, match="unsupported currency"):
        calculate_price_minor("1", "1", currency="XYZ")
    with pytest.raises(ValueError, match="version 1"):
        calculate_price_minor("1", "1", model_version=2)


def test_invalid_tiers_and_unknown_pricing_terms_are_rejected():
    with pytest.raises(ValueError, match="open ended"):
        calculate_price_minor("100", "0", pricing_model="tiered", pricing_terms={
            "tiers": [{"up_to_quantity": "100", "unit_rate": "0.1"}],
        })
    with pytest.raises(ValueError):
        normalize_rate_terms("unit", 1, "1", {"unrecognized": True}, "USD")


def test_proration_requires_explicit_aware_period():
    with pytest.raises(ValueError, match="billing period"):
        calculate_price_minor("1", "0", pricing_terms={"period_fee_minor": 500})
    with pytest.raises(ValueError, match="UTC offset"):
        calculate_price_minor("1", "0", pricing_terms={"period_fee_minor": 500}, context={
            "period_start": "2026-07-01T00:00:00",
            "period_end": "2026-08-01T00:00:00Z",
        })
