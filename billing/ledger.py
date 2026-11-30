"""Exactly-once journal posting and accounting-period helpers."""
import uuid
from datetime import date, datetime, timezone

from .domain import digest


def period_bounds(occurred_at):
    if isinstance(occurred_at, datetime):
        if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            raise ValueError("accounting period source time must be timezone-aware")
        day = occurred_at.astimezone(timezone.utc).date()
    elif isinstance(occurred_at, date):
        day = occurred_at
    else:
        raise ValueError("accounting period source time must be a date or datetime")
    start = date(day.year, day.month, 1)
    end = date(day.year + (day.month == 12), 1 if day.month == 12 else day.month + 1, 1)
    return start, end


async def ensure_open_period(conn, account_id, occurred_at, actor_id):
    start, end = period_bounds(occurred_at)
    period_id = "period_" + digest([account_id, start.isoformat()])[:24]
    await conn.execute(
        """INSERT INTO ledger_periods(period_id,account_id,period_start,period_end,opened_by)
           VALUES($1,$2,$3,$4,$5)
           ON CONFLICT(account_id,period_start) DO NOTHING""",
        period_id, account_id, start, end, actor_id,
    )
    return await conn.fetchrow(
        """SELECT * FROM ledger_periods
           WHERE account_id=$1 AND period_start=$2 FOR UPDATE""",
        account_id, start,
    )


async def post_adjustment(conn, *, account_id, period_id, adjustment_id, amount_minor, currency, decision_id):
    if type(amount_minor) is not int or amount_minor == 0 or amount_minor == -(2**63):
        raise ValueError("ledger adjustment must be a nonzero signed 64-bit minor-unit amount")
    transaction_id = "txn_" + uuid.uuid4().hex
    await conn.execute(
        """INSERT INTO ledger_transactions
           (transaction_id,account_id,period_id,currency,economic_effect_key,adjustment_id,reversal_of,request_key)
           VALUES($1,$2,$3,$4,$5,$6,NULL,$7)""",
        transaction_id, account_id, period_id, currency,
        "approved-adjustment:" + adjustment_id, adjustment_id, "approval:" + decision_id,
    )
    magnitude = abs(amount_minor)
    first_code = "revenue_adjustments" if amount_minor < 0 else "accounts_receivable"
    second_code = "accounts_receivable" if amount_minor < 0 else "billing_adjustment_revenue"
    await conn.execute(
        """INSERT INTO ledger_postings
           (transaction_id,line_no,account_id,account_code,debit_minor,credit_minor)
           VALUES($1,1,$2,$3,$4,0),($1,2,$2,$5,0,$4)""",
        transaction_id, account_id, first_code, magnitude, second_code,
    )
    return transaction_id


async def post_reversal(conn, *, account_id, period_id, original, request_key):
    transaction_id = "txn_" + uuid.uuid4().hex
    await conn.execute(
        """INSERT INTO ledger_transactions
           (transaction_id,account_id,period_id,currency,economic_effect_key,adjustment_id,reversal_of,request_key)
           VALUES($1,$2,$3,$4,$5,NULL,$6,$7)""",
        transaction_id, account_id, period_id, original["currency"],
        "reversal:" + original["transaction_id"], original["transaction_id"], request_key,
    )
    original_lines = await conn.fetch(
        """SELECT line_no,account_code,debit_minor,credit_minor
           FROM ledger_postings WHERE transaction_id=$1 AND account_id=$2 ORDER BY line_no""",
        original["transaction_id"], account_id,
    )
    if len(original_lines) < 2:
        raise ValueError("original journal is incomplete and cannot be reversed")
    for line in original_lines:
        await conn.execute(
            """INSERT INTO ledger_postings
               (transaction_id,line_no,account_id,account_code,debit_minor,credit_minor)
               VALUES($1,$2,$3,$4,$5,$6)""",
            transaction_id, line["line_no"], account_id, line["account_code"],
            line["credit_minor"], line["debit_minor"],
        )
    return transaction_id
