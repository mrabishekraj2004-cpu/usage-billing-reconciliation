"""Versioned Decimal-only billing price calculations."""
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP, localcontext
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

CURRENCY_MINOR_UNITS = {
    **{code: 2 for code in "USD EUR GBP CAD AUD NZD CHF CNY INR BRL MXN SGD HKD TWD AED SAR SEK NOK DKK PLN CZK HUF THB IDR MYR PHP PKR ZAR TRY ILS ARS RUB UAH KZT RON BGN RSD GEL MAD EGP NGN GHS COP PEN CRC DOP GTQ HNL NIO PAB UYU BOB JMD TTD XCD XCG".split()},
    **{code: 0 for code in "BIF CLP DJF GNF ISK JPY KMF KRW PYG RWF UGX UYI VND VUV XAF XOF XPF".split()},
    **{code: 3 for code in "BHD IQD JOD KWD LYD OMR TND".split()},
}
SUPPORTED_PRICING_MODELS = {"unit", "tiered", "volume", "allowance", "package", "commitment"}
MAX_MINOR = 9_223_372_036_854_775_807


def _decimal(value: Any) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValueError("financial values must be decimal strings or integers, never floats")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid decimal value") from exc
    if not result.is_finite() or result < 0:
        raise ValueError("decimal value must be finite and nonnegative")
    if result.as_tuple().exponent < -6:
        raise ValueError("decimal value supports at most six fractional places")
    if result >= Decimal("100000000000000"):
        raise ValueError("decimal value exceeds the numeric(20,6) range")
    return result


def _reject_floats(value: Any) -> None:
    if isinstance(value, float):
        raise ValueError("financial values must not contain binary floating-point values")
    if isinstance(value, dict):
        for item in value.values():
            _reject_floats(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_floats(item)


class StrictPricingModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    @field_validator("*", mode="before")
    @classmethod
    def no_float_inputs(cls, value):
        _reject_floats(value)
        return value


class CommonTerms(StrictPricingModel):
    discount_percent: Decimal = Decimal("0")
    credit_minor: int = 0
    period_fee_minor: int | None = None
    billing_period_start: datetime | None = None
    billing_period_end: datetime | None = None
    active_from: datetime | None = None
    active_to: datetime | None = None

    @field_validator("billing_period_start", "billing_period_end", "active_from", "active_to")
    @classmethod
    def require_aware_term_timestamps(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("pricing period timestamps must include a UTC offset")
        return value

    @model_validator(mode="after")
    def valid_term_intervals(self):
        if (self.billing_period_start is None) != (self.billing_period_end is None):
            raise ValueError("pricing terms require both billing period boundaries")
        if (self.active_from is None) != (self.active_to is None):
            raise ValueError("pricing terms require both active interval boundaries")
        if self.billing_period_start is not None and self.billing_period_end <= self.billing_period_start:
            raise ValueError("billing_period_end must be after billing_period_start")
        if self.active_from is not None and self.active_to <= self.active_from:
            raise ValueError("active_to must be after active_from")
        return self

    @field_validator("discount_percent")
    @classmethod
    def valid_discount(cls, value):
        _decimal(value)
        if value > 100:
            raise ValueError("discount_percent must be between 0 and 100")
        return value

    @field_validator("credit_minor", "period_fee_minor")
    @classmethod
    def valid_minor_amount(cls, value):
        if value is not None and (type(value) is not int or value < 0 or value > MAX_MINOR):
            raise ValueError("minor-unit amount must be a nonnegative integer within bigint range")
        return value


class TierBand(StrictPricingModel):
    up_to_quantity: Decimal | None
    unit_rate: Decimal

    @field_validator("up_to_quantity", "unit_rate")
    @classmethod
    def valid_decimal(cls, value):
        if value is not None:
            _decimal(value)
        return value


class VolumeBand(StrictPricingModel):
    min_quantity: Decimal
    unit_rate: Decimal

    @field_validator("min_quantity", "unit_rate")
    @classmethod
    def valid_decimal(cls, value):
        _decimal(value)
        return value


class UnitTerms(CommonTerms):
    pass


class TieredTerms(CommonTerms):
    tiers: list[TierBand]

    @model_validator(mode="after")
    def valid_tiers(self):
        if not self.tiers:
            raise ValueError("tiered pricing requires at least one tier")
        previous = Decimal("0")
        for index, tier in enumerate(self.tiers):
            if tier.up_to_quantity is None:
                if index != len(self.tiers) - 1:
                    raise ValueError("only the final tier may be open ended")
            else:
                if tier.up_to_quantity <= previous:
                    raise ValueError("tier boundaries must be strictly increasing")
                previous = tier.up_to_quantity
        if self.tiers[-1].up_to_quantity is not None:
            raise ValueError("the final tier must be open ended")
        return self


class VolumeTerms(CommonTerms):
    bands: list[VolumeBand]

    @model_validator(mode="after")
    def valid_bands(self):
        if not self.bands or self.bands[0].min_quantity != 0:
            raise ValueError("volume pricing must begin with a zero minimum band")
        boundaries = [band.min_quantity for band in self.bands]
        if boundaries != sorted(set(boundaries)):
            raise ValueError("volume band minimums must be strictly increasing")
        return self


class AllowanceTerms(CommonTerms):
    included_quantity: Decimal

    @field_validator("included_quantity")
    @classmethod
    def valid_allowance(cls, value):
        _decimal(value)
        return value


class PackageTerms(CommonTerms):
    package_size: Decimal
    package_rate: Decimal

    @field_validator("package_size")
    @classmethod
    def valid_package_size(cls, value):
        if _decimal(value) <= 0:
            raise ValueError("package_size must be greater than zero")
        return value

    @field_validator("package_rate")
    @classmethod
    def valid_package_rate(cls, value):
        _decimal(value)
        return value


class CommitmentTerms(CommonTerms):
    commitment_minor: int

    @field_validator("commitment_minor")
    @classmethod
    def valid_commitment(cls, value):
        if type(value) is not int or value < 0 or value > MAX_MINOR:
            raise ValueError("commitment_minor must be a nonnegative integer within bigint range")
        return value


TERMS_MODELS = {
    "unit": UnitTerms,
    "tiered": TieredTerms,
    "volume": VolumeTerms,
    "allowance": AllowanceTerms,
    "package": PackageTerms,
    "commitment": CommitmentTerms,
}


class PricingContext(StrictPricingModel):
    period_start: datetime | None = None
    period_end: datetime | None = None
    active_from: datetime | None = None
    active_to: datetime | None = None

    @field_validator("period_start", "period_end", "active_from", "active_to")
    @classmethod
    def require_aware_datetime(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("proration timestamps must include a UTC offset")
        return value

    @model_validator(mode="after")
    def validate_intervals(self):
        if (self.period_start is None) != (self.period_end is None):
            raise ValueError("proration requires both period_start and period_end")
        if (self.active_from is None) != (self.active_to is None):
            raise ValueError("proration requires both active_from and active_to")
        if self.period_start is not None and self.period_end <= self.period_start:
            raise ValueError("period_end must be after period_start")
        if self.active_from is not None and self.active_to <= self.active_from:
            raise ValueError("active_to must be after active_from")
        return self


def _currency_exponent(currency: str) -> int:
    if not isinstance(currency, str) or currency not in CURRENCY_MINOR_UNITS:
        raise ValueError(f"unsupported currency: {currency}")
    return CURRENCY_MINOR_UNITS[currency]


def currency_minor_unit(currency: str) -> int:
    return _currency_exponent(currency)


def _canonical(value: Any):
    if isinstance(value, Decimal):
        return format(value.quantize(Decimal("0.000001")), "f")
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def normalize_rate_terms(pricing_model, model_version, unit_rate, pricing_terms, currency):
    if type(model_version) is not int or model_version != 1:
        raise ValueError("only pricing model version 1 is supported")
    if pricing_model not in TERMS_MODELS:
        raise ValueError(f"unsupported pricing model: {pricing_model}")
    _currency_exponent(currency)
    if not isinstance(pricing_terms, dict):
        raise ValueError("pricing_terms must be an object")
    _reject_floats(pricing_terms)
    rate = _decimal(unit_rate)
    model = TERMS_MODELS[pricing_model].model_validate(pricing_terms)
    return format(rate.quantize(Decimal("0.000001")), "f"), _canonical(model.model_dump(mode="python", exclude_defaults=True))


def _elapsed_microseconds(start: datetime, end: datetime) -> int:
    delta = end.astimezone(timezone.utc) - start.astimezone(timezone.utc)
    return delta.days * 86_400_000_000 + delta.seconds * 1_000_000 + delta.microseconds


def _period_fee_major(terms: CommonTerms, context: PricingContext | None, exponent: int) -> Decimal:
    fee_minor = terms.period_fee_minor
    if fee_minor is None or fee_minor == 0:
        return Decimal("0")
    if context is None:
        if terms.billing_period_start is not None:
            context = PricingContext(
                period_start=terms.billing_period_start,
                period_end=terms.billing_period_end,
                active_from=terms.active_from,
                active_to=terms.active_to,
            )
    if context is None or context.period_start is None or context.period_end is None:
        raise ValueError("period_fee_minor requires a billing period in PricingContext or pricing_terms")
    active_from = context.active_from or context.period_start
    active_to = context.active_to or context.period_end
    period_us = _elapsed_microseconds(context.period_start, context.period_end)
    overlap_start = max(context.period_start.astimezone(timezone.utc), active_from.astimezone(timezone.utc))
    overlap_end = min(context.period_end.astimezone(timezone.utc), active_to.astimezone(timezone.utc))
    overlap_us = max(0, _elapsed_microseconds(overlap_start, overlap_end)) if overlap_end > overlap_start else 0
    factor = Decimal(overlap_us) / Decimal(period_us)
    return Decimal(fee_minor) * factor / Decimal(10 ** exponent)


def _parse_terms(value):
    if value is None:
        return {}
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("pricing_terms must be an object")
    return value


def calculate_price_minor(
    quantity,
    unit_rate,
    *,
    pricing_model="unit",
    model_version=1,
    pricing_terms=None,
    currency="USD",
    context=None,
) -> int:
    """Calculate without floats and round once at the currency boundary."""
    qty = _decimal(quantity)
    rate = _decimal(unit_rate)
    exponent = _currency_exponent(currency)
    if type(model_version) is not int or model_version != 1:
        raise ValueError("only pricing model version 1 is supported")
    if pricing_model not in TERMS_MODELS:
        raise ValueError(f"unsupported pricing model: {pricing_model}")
    raw_terms = _parse_terms(pricing_terms or {})
    _reject_floats(raw_terms)
    terms = TERMS_MODELS[pricing_model].model_validate(raw_terms)
    if context is not None and not isinstance(context, PricingContext):
        context = PricingContext.model_validate(context)

    with localcontext() as decimal_context:
        decimal_context.prec = 80
        if pricing_model == "unit":
            amount = qty * rate
        elif pricing_model == "tiered":
            amount = Decimal("0")
            previous = Decimal("0")
            remaining = qty
            for tier in terms.tiers:
                capacity = None if tier.up_to_quantity is None else tier.up_to_quantity - previous
                charged = remaining if capacity is None else min(remaining, capacity)
                amount += charged * tier.unit_rate
                remaining -= charged
                if remaining <= 0:
                    break
                previous = tier.up_to_quantity
        elif pricing_model == "volume":
            selected = terms.bands[0]
            for band in terms.bands:
                if qty >= band.min_quantity:
                    selected = band
                else:
                    break
            amount = qty * selected.unit_rate
        elif pricing_model == "allowance":
            amount = max(Decimal("0"), qty - terms.included_quantity) * rate
        elif pricing_model == "package":
            count = (qty / terms.package_size).to_integral_value(rounding=ROUND_CEILING)
            amount = count * terms.package_rate
        else:
            amount = max(qty * rate, Decimal(terms.commitment_minor) / Decimal(10 ** exponent))

        amount += _period_fee_major(terms, context, exponent)
        amount -= amount * terms.discount_percent / Decimal("100")
        credit_major = Decimal(terms.credit_minor) / Decimal(10 ** exponent)
        amount = max(Decimal("0"), amount - credit_major)
        minor = int((amount * Decimal(10 ** exponent)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if minor > MAX_MINOR:
        raise ValueError("calculated charge exceeds PostgreSQL bigint range")
    return minor


def calculate_rate_minor(quantity, rate, *, context=None) -> int:
    """Calculate with a pricing_versions mapping returned by PostgreSQL."""
    return calculate_price_minor(
        quantity,
        rate["unit_rate"],
        pricing_model=rate["pricing_model"],
        model_version=rate["model_version"],
        pricing_terms=rate["pricing_terms"],
        currency=rate["currency"],
        context=context,
    )
