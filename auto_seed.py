import os
import random
import sqlite3
from datetime import date, datetime, timedelta


def _parse_date(date_str):
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def ensure_up_to_date_records(db_path="powerloom.db", max_backfill_days=90):
    """
    Ensure daily_output has records up to today's date.
    Checks MAX(date) in daily_output and backfills only missing days up to today,
    using active workers and active looms. Safe and idempotent across concurrent calls.
    Returns the number of inserted rows.
    """
    if os.getenv("AUTO_SEED_RECORDS", "true").lower() not in ("true", "1", "yes"):
        return 0

    if not os.path.exists(db_path):
        return 0

    today = date.today()
    today_str = today.isoformat()

    conn = sqlite3.connect(db_path, timeout=10.0)
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA foreign_keys = ON;")
        # Acquire write lock up front so two simultaneous requests never double-seed
        cursor.execute("BEGIN IMMEDIATE;")

        cursor.execute("SELECT MAX(date) FROM daily_output")
        row = cursor.fetchone()
        max_date = _parse_date(row[0]) if row and row[0] else None

        if max_date is not None and max_date >= today:
            conn.rollback()
            return 0

        cursor.execute("SELECT worker_name FROM workers WHERE active_status='Active'")
        workers = [r[0] for r in cursor.fetchall()]

        cursor.execute(
            "SELECT loom_number, COALESCE(expected_daily_production, 100) FROM looms WHERE status='Active'"
        )
        looms = cursor.fetchall()

        if not workers or not looms:
            conn.rollback()
            return 0

        if max_date is None:
            start_date = today - timedelta(days=13)
        else:
            start_date = max_date + timedelta(days=1)

        earliest_allowed = today - timedelta(days=max_backfill_days)
        if start_date < earliest_allowed:
            start_date = earliest_allowed

        shifts = ["Morning", "Night"]
        records = []
        current_date = start_date

        while current_date <= today:
            date_str = current_date.isoformat()
            # 75% to 90% of active workers work on a typical day
            daily_count = min(
                len(workers),
                max(1, int(len(workers) * random.uniform(0.75, 0.90))),
            )
            daily_workers = random.sample(workers, k=daily_count)

            loom_pool = list(looms)
            random.shuffle(loom_pool)

            for idx, worker_name in enumerate(daily_workers):
                loom_number, expected_prod = loom_pool[idx % len(loom_pool)]
                expected_prod = max(60, int(expected_prod or 100))
                shift = random.choice(shifts)

                # ~3% chance of a low-output/short-run anomaly for ML insights & dashboard alerts
                if random.random() < 0.03:
                    output_qty = random.randint(max(35, int(expected_prod * 0.35)), max(50, int(expected_prod * 0.55)))
                    run_time = round(random.uniform(7.5, 10.5), 1)
                else:
                    output_qty = int(random.gauss(expected_prod * 1.15, 18))
                    output_qty = max(int(expected_prod * 0.6), min(int(expected_prod * 1.75), output_qty))
                    run_time = 12.0 if random.random() > 0.06 else round(random.uniform(10.5, 11.8), 1)

                records.append((date_str, worker_name, loom_number, shift, output_qty, run_time))

            current_date += timedelta(days=1)

        if records:
            cursor.executemany(
                """
                INSERT INTO daily_output (date, worker_name, loom_number, shift, output_quantity, run_time_hours)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                records,
            )

        conn.commit()
        return len(records)
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"Auto-seed notice: {e}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    inserted = ensure_up_to_date_records()
    print(f"Auto-seed complete: {inserted} new daily_output record(s) added up to {date.today().isoformat()}.")
