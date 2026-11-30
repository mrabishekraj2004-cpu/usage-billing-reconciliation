"""Property and fuzz checks for authoritative financial pricing."""
from decimal import Decimal, ROUND_HALF_UP, localcontext

from hypothesis import given, settings, strategies as st

from billing.pricing import calculate_price_minor, normalize_rate_terms


NONNEGATIVE = st.decimals(
    min_value=Decimal("0"),
    max_value=Decimal("1000000"),
    places=6,
    allow_nan=False,
    allow_infinity=False,
)


@settings(max_examples=250, deadline=None)
@given(quantity=NONNEGATIVE, rate=NONNEGATIVE)
def test_unit_pricing_matches_decimal_minor_unit_rounding(quantity, rate):
    with localcontext() as context:
        context.prec = 80
        expected = int(
            (quantity * rate * Decimal("100")).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
    actual = calculate_price_minor(str(quantity), str(rate), currency="USD")
    assert actual == expected
    assert actual >= 0


@settings(max_examples=250, deadline=None)
@given(first=NONNEGATIVE, second=NONNEGATIVE, rate=NONNEGATIVE)
def test_unit_pricing_is_monotone_for_nonnegative_usage(first, second, rate):
    lower, upper = sorted((first, second))
    lower_charge = calculate_price_minor(str(lower), str(rate))
    upper_charge = calculate_price_minor(str(upper), str(rate))
    assert lower_charge <= upper_charge


@settings(max_examples=250, deadline=None)
@given(
    quantity=NONNEGATIVE,
    rate=NONNEGATIVE,
    discount=st.decimals(
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        places=2,
        allow_nan=False,
        allow_infinity=False,
    ),
    credit=st.integers(min_value=0, max_value=1_000_000),
)
def test_discount_and_credit_never_create_negative_or_higher_charges(
    quantity, rate, discount, credit
):
    base = calculate_price_minor(str(quantity), str(rate))
    adjusted = calculate_price_minor(
        str(quantity),
        str(rate),
        pricing_terms={
            "discount_percent": str(discount),
            "credit_minor": credit,
        },
    )
    assert 0 <= adjusted <= base


JSON_SCALAR = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(10**12), max_value=10**12),
    st.floats(allow_nan=True, allow_infinity=True, width=64),
    st.text(max_size=24),
)
JSON_VALUE = st.recursive(
    JSON_SCALAR,
    lambda children: st.lists(children, max_size=4)
    | st.dictionaries(st.text(max_size=16), children, max_size=4),
    max_leaves=18,
)


@settings(max_examples=250, deadline=None)
@given(terms=st.dictionaries(st.text(max_size=16), JSON_VALUE, max_size=8))
def test_fuzzed_pricing_terms_fail_closed_or_round_trip_canonically(terms):
    try:
        unit_rate, canonical_terms = normalize_rate_terms(
            "unit", 1, "0", terms, "USD"
        )
    except (TypeError, ValueError):
        return
    assert isinstance(unit_rate, str)
    assert isinstance(canonical_terms, dict)
    repeated_rate, repeated_terms = normalize_rate_terms(
        "unit", 1, unit_rate, canonical_terms, "USD"
    )
    assert repeated_rate == unit_rate
    assert repeated_terms == canonical_terms
