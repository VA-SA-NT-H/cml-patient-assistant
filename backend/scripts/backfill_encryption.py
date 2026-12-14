"""Backfill Fernet encryption for legacy plaintext free-text columns (P2-3).

Dual-read is already live in database.py, so this only needs to run once
after deploy. Idempotent: values that already look like Fernet tokens are
skipped. Dry-run by default (prints per-column counts); pass --apply to write.

Usage (from backend/):
    python scripts/backfill_encryption.py          # dry run
    python scripts/backfill_encryption.py --apply  # encrypt plaintext rows
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import get_db_connection  # noqa: E402
from encryption import encrypt_value, is_encrypted_value  # noqa: E402

# (table, primary-key column, encrypted text column)
TARGETS = [
    ("lab_results", "id", "value"),
    ("messages", "id", "content"),
    ("sessions", "session_id", "title"),
    ("lab_results", "id", "notes"),
    ("treatments", "id", "reason_for_change"),
    ("checkup_records", "id", "doctor_advice"),
    ("checkup_records", "id", "medications_bought"),
    ("checkup_records", "id", "medication_cost"),
    ("checkup_reminders", "id", "bring_items"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write encrypted values (default: dry run)")
    args = parser.parse_args()

    conn = get_db_connection()
    cursor = conn.cursor()
    total = 0
    for table, pk, column in TARGETS:
        cursor.execute(f"SELECT {pk}, {column} FROM {table} WHERE {column} IS NOT NULL")
        rows = cursor.fetchall()
        pending = [(pk_val, val) for pk_val, val in rows if val and not is_encrypted_value(val)]
        print(f"{table}.{column}: {len(pending)} plaintext row(s) of {len(rows)}")
        total += len(pending)
        if args.apply:
            for pk_val, val in pending:
                cursor.execute(
                    f"UPDATE {table} SET {column} = %s WHERE {pk} = %s",
                    (encrypt_value(val), pk_val),
                )
            conn.commit()

    # Sensitive setting (composite PK key+user_id): legacy plaintext Gemini keys
    cursor.execute(
        "SELECT user_id, value FROM user_settings WHERE key = 'gemini_api_key' AND value IS NOT NULL"
    )
    rows = cursor.fetchall()
    pending = [(uid, val) for uid, val in rows if val and not is_encrypted_value(val)]
    print(f"user_settings.gemini_api_key: {len(pending)} plaintext row(s) of {len(rows)}")
    total += len(pending)
    if args.apply:
        for uid, val in pending:
            cursor.execute(
                "UPDATE user_settings SET value = %s WHERE key = 'gemini_api_key' AND user_id = %s",
                (encrypt_value(val), uid),
            )
        conn.commit()
    conn.close()
    print(f"{'Applied' if args.apply else 'Dry run'}: {total} row(s) to encrypt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
