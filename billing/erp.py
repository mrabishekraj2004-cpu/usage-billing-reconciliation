"""Tenant-scoped, deterministic journal export boundary for ERP adapters.

This module formats posted journal rows only. It does not send data to an ERP.
"""
import csv
import io


def csv_journal_export(transaction, postings):
    debits=sum(row["debit_minor"] for row in postings)
    credits=sum(row["credit_minor"] for row in postings)
    if len(postings)<2 or debits<=0 or debits!=credits:
        raise ValueError("only balanced posted journals can be exported")
    output=io.StringIO(newline="")
    writer=csv.writer(output,lineterminator="\n")
    writer.writerow([
        "account_id","transaction_id","posted_at","currency","line_no",
        "account_code","debit_minor","credit_minor",
    ])
    posted_at=transaction["posted_at"].isoformat().replace("+00:00","Z")
    for row in postings:
        writer.writerow([
            transaction["account_id"],transaction["transaction_id"],posted_at,
            transaction["currency"],row["line_no"],row["account_code"],
            row["debit_minor"],row["credit_minor"],
        ])
    return output.getvalue()
