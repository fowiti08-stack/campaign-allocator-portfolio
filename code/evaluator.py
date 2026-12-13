#!/usr/bin/env python3
import csv
import json
import sys


def main():
    if len(sys.argv) != 3:
        print("Usage: evaluator.py <marketing_requests.csv> <output.csv>",
              file=sys.stderr)
        return 2
    request_path, output_path = sys.argv[1:]
    with open(request_path, encoding="utf-8", newline="") as handle:
        requests = list(csv.DictReader(handle))
    with open(output_path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    errors = []
    if len(rows) != len(requests):
        errors.append(f"row count is {len(rows)}, expected {len(requests)}")
    request_ids = [r["case_id"] for r in requests]
    output_ids = [r["case_id"] for r in rows]
    if set(output_ids) != set(request_ids):
        errors.append("case_id coverage differs")
    budgets = {r["case_id"]: float(r["budget_usd"]) for r in requests}
    for row in rows:
        case_id = row["case_id"]
        for field in (
            "allocations_json", "decision_metrics_json",
            "creative_recommendations_json", "comparisons_json",
            "evidence_refs_json",
        ):
            value = json.loads(row[field])
            if not isinstance(value, list):
                errors.append(f"{case_id}: {field} is not a JSON array")
        allocated = sum(
            float(item["allocation_usd"])
            for item in json.loads(row["allocations_json"])
        )
        unallocated = float(row["unallocated_budget_usd"])
        if abs(allocated + unallocated - budgets.get(
                case_id, allocated + unallocated)) > 0.01:
            errors.append(f"{case_id}: budget reconciliation failed")
    if errors:
        print("\n".join(errors))
        return 1
    print(f"PASS: validated {len(rows)} campaign plans")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
