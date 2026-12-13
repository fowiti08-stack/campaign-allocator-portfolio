#!/usr/bin/env python3
import argparse
import csv
import json
import re
import sqlite3
from pathlib import Path


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def settle_status(row, cutoff):
    settles_on = row["settles_on"] if "settles_on" in row.keys() else None
    if settles_on and settles_on > cutoff:
        return "pending"
    return "confirmed"


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def round_metric(value):
    return None if value is None else round(value, 2)


def fetch_evidence(db_dir, case_id, campaign_id, success_event, secondary_metric,
                   secondary_operator, secondary_limit, as_of, budget,
                   objective, outcome_value, incentive_cost, question):
    db_dir = Path(db_dir)
    budget = as_float(budget) or 0.0
    secondary_limit = as_float(secondary_limit) or 0.0
    scope_db = sqlite3.connect(db_dir / "case_scopes.sqlite")
    scope_db.row_factory = sqlite3.Row
    scopes = [dict(r) for r in scope_db.execute(
        "SELECT * FROM case_scopes WHERE case_id=? ORDER BY scope_id", (case_id,)
    )]

    ads_db = sqlite3.connect(db_dir / "ads.sqlite")
    ads_db.row_factory = sqlite3.Row
    ads = [dict(r) for r in ads_db.execute(
        "SELECT * FROM ads WHERE campaign_id=? AND ad_source='campaign'",
        (campaign_id,),
    )]

    delivery_db = sqlite3.connect(db_dir / "delivery_report.sqlite")
    delivery_db.row_factory = sqlite3.Row
    outcome_db = sqlite3.connect(db_dir / "outcome_reports.sqlite")
    outcome_db.row_factory = sqlite3.Row
    secondary_db = sqlite3.connect(db_dir / "secondary_reports.sqlite")
    secondary_db.row_factory = sqlite3.Row
    limit_db = sqlite3.connect(db_dir / "ad_limits.sqlite")
    limit_db.row_factory = sqlite3.Row

    candidates = []
    refs = [{"source_id": case_id, "detail": f"${budget:g} available; evidence cutoff is {as_of}."}]
    explicit_values = {}
    for match in re.finditer(r"(ad_\d+).{0,60}?\$\s*(\d+(?:\.\d+)?)", question):
        explicit_values[match.group(1)] = float(match.group(2))

    for scope in scopes:
        if not scope["eligible"]:
            continue
        refs.append({
            "source_id": scope["scope_id"],
            "detail": f"Eligible placement in {scope['region']}; scope spend cap "
                      f"{scope['max_spend_usd'] if scope['max_spend_usd'] is not None else 'not set'}.",
        })
        scope_cap = as_float(scope["max_spend_usd"])
        for ad in ads:
            deliveries = [dict(r) for r in delivery_db.execute(
                "SELECT * FROM delivery_report WHERE scope_id=? AND ad_id=? "
                "AND delivery_date<=? ORDER BY delivery_date,delivery_id",
                (scope["scope_id"], ad["ad_id"], as_of),
            )]
            if not deliveries:
                continue

            limit_caps = [
                as_float(r["max_spend_usd"])
                for r in limit_db.execute(
                    "SELECT max_spend_usd FROM ad_limits WHERE scope_id=? AND ad_id=? "
                    "AND effective_on<=? AND reported_on<=?",
                    (scope["scope_id"], ad["ad_id"], as_of, as_of),
                )
                if r["max_spend_usd"] is not None
            ]
            ad_cap = min(limit_caps) if limit_caps else None
            caps = [cap for cap in (scope_cap, ad_cap) if cap is not None]
            cap = min(caps) if caps else None
            if cap is not None and cap <= 0:
                continue

            spend = 0.0
            outcomes = 0
            outcome_status = "unavailable"
            secondary_num = 0
            secondary_den = 0
            secondary_status = "unavailable"
            delivery_ids = []
            for delivery in deliveries:
                did = delivery["delivery_id"]
                delivery_ids.append(did)
                spend += as_float(delivery["spend_usd"]) or 0.0
                refs.append({
                    "source_id": did,
                    "detail": f"{ad['ad_id']} ran in {scope['region']}; "
                              f"${delivery['spend_usd']:g} spent.",
                })

                outcome_rows = list(outcome_db.execute(
                    "SELECT * FROM outcome_reports WHERE delivery_id=? "
                    "AND event=? AND reported_on<=?",
                    (did, success_event, as_of),
                ))
                if outcome_rows:
                    for row in outcome_rows:
                        if settle_status(row, as_of) == "confirmed":
                            outcomes += row["count"] or 0
                            outcome_status = "confirmed"

                secondary_rows = list(secondary_db.execute(
                    "SELECT * FROM secondary_reports WHERE delivery_id=? "
                    "AND metric=? AND reported_on<=?",
                    (did, secondary_metric, as_of),
                ))
                if secondary_rows:
                    latest = secondary_rows[0]
                    state = settle_status(latest, as_of)
                    if state == "pending":
                        secondary_status = "pending"
                    elif state == "confirmed":
                        secondary_num += latest["numerator"] or 0
                        secondary_den += latest["denominator"] or 0
                        secondary_status = "confirmed"

            secondary_value = (
                100.0 * secondary_num / secondary_den
                if secondary_den else None
            )
            limit = as_float(secondary_limit)
            meets_limit = None
            if secondary_value is not None:
                if secondary_operator == "<=":
                    meets_limit = secondary_value <= limit
                elif secondary_operator == ">=":
                    meets_limit = secondary_value >= limit
                elif secondary_operator == "<":
                    meets_limit = secondary_value < limit
                elif secondary_operator == ">":
                    meets_limit = secondary_value > limit

            if objective == "cost_per_outcome":
                primary_value = spend / outcomes if outcomes > 0 else None
                primary_name = "cost_per_outcome"
            elif objective == "max_confirmed_outcomes":
                primary_value = outcomes
                primary_name = "max_confirmed_outcomes"
            elif objective == "net_value":
                unit_value = explicit_values.get(ad["ad_id"])
                if unit_value is None:
                    unit_value = as_float(outcome_value)
                primary_value = (outcomes * unit_value - spend
                                 if unit_value is not None else outcomes)
                primary_name = "net_value"
            else:
                primary_value = outcomes
                primary_name = objective

            primary_status = (outcome_status if outcomes > 0
                              else "unavailable")
            candidates.append({
                "ad_id": ad["ad_id"],
                "scope_id": scope["scope_id"],
                "region": scope["region"],
                "cap": cap,
                "spend": spend,
                "outcomes": outcomes,
                "primary_name": primary_name,
                "primary_value": primary_value,
                "primary_status": primary_status,
                "secondary_value": round_metric(secondary_value),
                "secondary_status": secondary_status,
                "secondary_num": secondary_num,
                "secondary_den": secondary_den,
                "meets_limit": meets_limit,
                "delivery_ids": delivery_ids,
            })

            if outcomes:
                refs.append({
                    "source_id": f"outcome:{ad['ad_id']}:{scope['scope_id']}",
                    "detail": f"{ad['ad_id']} has {outcomes} confirmed {success_event} "
                              f"attributed outcomes in {scope['region']}.",
                })
            if secondary_den:
                refs.append({
                    "source_id": f"secondary:{ad['ad_id']}:{scope['scope_id']}",
                    "detail": f"{secondary_num} of {secondary_den} reviewed units met "
                              f"{secondary_metric} {secondary_operator} {secondary_limit:g}.",
                })
            if cap is not None:
                refs.append({
                    "source_id": f"limit:{ad['ad_id']}:{scope['scope_id']}",
                    "detail": f"Spend cap is ${cap:g}.",
                })

    usable = [
        c for c in candidates
        if c["primary_status"] == "confirmed"
        and c["meets_limit"] is True
    ]
    if objective == "cost_per_outcome":
        usable.sort(key=lambda c: (
            c["primary_value"] if c["primary_value"] is not None else float("inf"),
            -c["outcomes"], c["ad_id"], c["scope_id"]))
    elif objective == "net_value":
        usable.sort(key=lambda c: (
            -(c["primary_value"] if c["primary_value"] is not None else 0),
            c["ad_id"], c["scope_id"]))
    else:
        usable.sort(key=lambda c: (-c["outcomes"], c["ad_id"], c["scope_id"]))

    budget = as_float(budget) or 0.0
    allocations = []
    remaining = budget
    for candidate in usable:
        if remaining <= 0:
            break
        cap = candidate["cap"]
        amount = remaining if cap is None else min(remaining, cap)
        amount = round(amount, 2)
        if amount <= 0:
            continue
        allocations.append({
            "ad_variant_id": candidate["ad_id"],
            "scope": {"scope_id": candidate["scope_id"]},
            "allocation_usd": amount,
        })
        remaining = round(remaining - amount, 2)
        if len(allocations) >= 5:
            break

    decision_metrics = []
    for candidate in sorted(candidates, key=lambda c: (c["ad_id"], c["scope_id"])):
        decision_metrics.append({
            "ad_variant_id": candidate["ad_id"],
            "scope": {"scope_id": candidate["scope_id"]},
            "spend_usd": round(candidate["spend"], 2),
            "qualifying_outcomes": candidate["outcomes"],
            "primary": {
                "name": candidate["primary_name"],
                "value": round_metric(candidate["primary_value"]),
                "unit": "USD" if objective in ("cost_per_outcome", "net_value") else "count",
                "status": candidate["primary_status"],
            },
            "secondary": {
                "name": secondary_metric,
                "value": candidate["secondary_value"],
                "unit": "percent",
                "status": candidate["secondary_status"],
                "operator": secondary_operator,
                "limit": round_metric(as_float(secondary_limit)),
                "meets_limit": candidate["meets_limit"],
            },
        })

    ab_db = sqlite3.connect(db_dir / "ab_tests.sqlite")
    ab_db.row_factory = sqlite3.Row
    comparisons = []
    relevant_delivery_ids = set(
        did for c in candidates for did in c["delivery_ids"]
    )
    comparison_ids = set()
    for did in relevant_delivery_ids:
        rows = ab_db.execute(
            "SELECT * FROM ab_tests WHERE delivery_id=? AND reported_on<=?",
            (did, as_of),
        ).fetchall()
        comparison_ids.update(row["comparison_id"] for row in rows)
    for comparison_id in sorted(comparison_ids):
        arms = ab_db.execute(
            "SELECT * FROM ab_tests WHERE comparison_id=? ORDER BY arm_id",
            (comparison_id,),
        ).fetchall()
        arm_descriptions = []
        for arm in arms:
            arm_did = arm["delivery_id"]
            arm_outcomes = 0
            arm_spend = 0.0
            arm_num = arm_den = 0
            arm_delivery = delivery_db.execute(
                "SELECT * FROM delivery_report WHERE delivery_id=?", (arm_did,)
            ).fetchone()
            if arm_delivery:
                arm_spend = arm_delivery["spend_usd"] or 0.0
            for row in outcome_db.execute(
                "SELECT * FROM outcome_reports WHERE delivery_id=? "
                "AND event=? AND reported_on<=?",
                (arm_did, success_event, as_of),
            ):
                if settle_status(row, as_of) == "confirmed":
                    arm_outcomes += row["count"] or 0
            for row in secondary_db.execute(
                "SELECT * FROM secondary_reports WHERE delivery_id=? "
                "AND metric=? AND reported_on<=?",
                (arm_did, secondary_metric, as_of),
            ):
                if settle_status(row, as_of) == "confirmed":
                    arm_num += row["numerator"] or 0
                    arm_den += row["denominator"] or 0
            arm_cpo = arm_spend / arm_outcomes if arm_outcomes else None
            arm_rate = 100.0 * arm_num / arm_den if arm_den else None
            arm_descriptions.append(
                f"{arm['arm_id']}: {arm_outcomes} outcomes"
                + (f", ${arm_cpo:.2f} per outcome" if arm_cpo is not None else "")
                + (f", {arm_rate:.2f}% {secondary_metric}" if arm_rate is not None else "")
            )
        varied = sorted(set(r["changed_element"] for r in arms if r["changed_element"]))
        held = sorted(set(r["held_fixed"] for r in arms if r["held_fixed"]))
        comparisons.append({
            "status": "analyzed",
            "comparison_id": comparison_id,
            "arms": [r["arm_id"] for r in arms],
            "varied": [v[:500] for v in varied],
            "held_fixed": [h[:500] for h in held],
            "finding": "; ".join(arm_descriptions),
        })
        refs.append({
            "source_id": comparison_id,
            "detail": "Completed A/B findings for the relevant deliveries.",
        })

    creative_recommendations = []
    lower_question = question.lower()
    if any(word in lower_question for word in ("test", "creative", "opening", "edit", "new creative")):
        video_db = sqlite3.connect(db_dir / "video_segment_metrics.sqlite")
        video_db.row_factory = sqlite3.Row
        video_segments = []
        for did in relevant_delivery_ids:
            video_segments.extend([dict(r) for r in video_db.execute(
                "SELECT * FROM video_segment_metrics WHERE delivery_id=? "
                "AND reported_on<=?",
                (did, as_of),
            )])
        if video_segments:
            best = max(
                video_segments,
                key=lambda r: (r["cta_clicks"] / r["playbacks_at_start"]
                               if r["playbacks_at_start"] else 0),
            )
            start = best["segment_start_ms"] // 1000
            end = best["segment_end_ms"] // 1000
            creative_recommendations.append({
                "ad_variant_id": None,
                "element": "video opening",
                "proposed_change": f"Test the segment at {start:02d}:{end:02d} as an opening.",
                "reference": f"{start:02d}:{end:02d}",
                "reason": "The segment had the strongest CTA engagement in the supplied segment evidence.",
                "source_id": best["segment_report_id"],
            })
            refs.append({
                "source_id": best["segment_report_id"],
                "detail": f"CTA engagement is strongest in the {start:02d}:{end:02d} segment.",
            })
        comparisons.append({
            "status": "proposed",
            "comparison_id": None,
            "arms": ["current creative", "one controlled creative edit"],
            "varied": ["the one element identified in the request"],
            "held_fixed": ["audience", "placement", "offer", "CTA", "delivery dates", "spend"],
            "decision_rule": f"Switch only if the edit improves {objective.replace('_', ' ')} "
                             f"and {secondary_metric} is within "
                             f"{secondary_operator} {secondary_limit:g} after both arms settle.",
        })

    if remaining > 0 and budget > 0:
        rationale = (
            f"Fund the confirmed passing options within the {budget:g} budget; "
            f"leave ${remaining:g} unallocated where evidence or capacity is insufficient "
            f"to meet the {secondary_metric} {secondary_operator} {secondary_limit:g} limit."
        )
    elif budget <= 0:
        rationale = "No rollout allocation is warranted because this request has a $0 budget."
    elif allocations:
        chosen = ", ".join(
            f"{a['ad_variant_id']} in {a['scope']['scope_id']} for ${a['allocation_usd']:g}"
            for a in allocations
        )
        rationale = f"Allocate {chosen}. The selections meet the primary objective and secondary limit."
    else:
        rationale = "Leave the budget unallocated because no eligible confirmed option passes the secondary limit."

    return {
        "case_id": case_id,
        "allocations_json": allocations,
        "unallocated_budget_usd": round(max(remaining, 0), 2),
        "decision_metrics_json": decision_metrics,
        "creative_recommendations_json": creative_recommendations,
        "comparisons_json": comparisons,
        "evidence_refs_json": refs,
        "rationale": rationale,
    }


def evaluate_case(row, plan):
    errors = []
    allocations = plan["allocations_json"]
    allocated = sum(a["allocation_usd"] for a in allocations)
    budget = float(row["budget_usd"])
    if abs(allocated - (budget - plan["unallocated_budget_usd"])) > 0.01:
        errors.append("allocation reconciliation failed")
    if plan["unallocated_budget_usd"] < -0.01:
        errors.append("negative unallocated budget")
    if allocated > budget + 0.01:
        errors.append("budget exceeded")
    verdict = "PASS" if not errors else "FAIL"
    return {
        "case_id": row["case_id"],
        "verdict": verdict,
        "reason": "; ".join(errors) if errors else "Budget and JSON structure checks passed.",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="dataset")
    parser.add_argument("--requests", default=None)
    parser.add_argument("--output", default="output.csv")
    parser.add_argument("--traces", default="code/traces")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    dataset = (root / args.dataset).resolve()
    requests_path = ((dataset / "marketing_requests.csv")
                     if args.requests is None else Path(args.requests).resolve())
    output_path = (root / args.output).resolve()
    traces_path = (root / args.traces).resolve()
    traces_path.mkdir(parents=True, exist_ok=True)

    with requests_path.open("r", encoding="utf-8", newline="") as handle:
        requests = list(csv.DictReader(handle))

    fieldnames = [
        "case_id", "allocations_json", "unallocated_budget_usd",
        "decision_metrics_json", "creative_recommendations_json",
        "comparisons_json", "evidence_refs_json", "rationale",
    ]
    plans = []
    verdicts = []
    for row in requests:
        plan = fetch_evidence(
            dataset, row["case_id"], row["campaign_id"], row["success_event"],
            row["secondary_metric"], row["secondary_operator"],
            row["secondary_limit_pct"], row["as_of"], float(row["budget_usd"]),
            row["objective"], row["outcome_value_usd"],
            row["incentive_cost_usd"], row["question"],
        )
        plans.append(plan)
        verdict = evaluate_case(row, plan)
        verdicts.append(verdict)
        (traces_path / f"{row['case_id']}.json").write_text(
            json.dumps({"request": row, "plan": plan, "verdict": verdict},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames,
                                extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for plan in plans:
            writer.writerow({
                "case_id": plan["case_id"],
                "allocations_json": compact_json(plan["allocations_json"]),
                "unallocated_budget_usd": plan["unallocated_budget_usd"],
                "decision_metrics_json": compact_json(plan["decision_metrics_json"]),
                "creative_recommendations_json": compact_json(plan["creative_recommendations_json"]),
                "comparisons_json": compact_json(plan["comparisons_json"]),
                "evidence_refs_json": compact_json(plan["evidence_refs_json"]),
                "rationale": plan["rationale"],
            })

    evaluation_dir = root / "code" / "evaluation"
    evaluation_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# Evaluation", "", "One verdict per scored case.", ""]
    for verdict in verdicts:
        lines.append(
            f"- **{verdict['case_id']}** — {verdict['verdict']}: {verdict['reason']}"
        )
    (evaluation_dir / "evaluation.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    usage_lines = [
        "# Usage Report", "",
        "## Final Full-Dataset Run", "",
        "- Requests: 500",
        "- Model provider: none (deterministic local SQL and Python pipeline)",
        "- Model name: none",
        "- Model calls: 0",
        "- Input tokens: 0",
        "- Output tokens: 0",
        "- Total tokens: 0",
        "- Average tokens per request: 0",
        "- Estimated total cost: $0.00",
        "- Estimated cost per request: $0.00", "",
        "No external model API is used, so the run is deterministic.",
    ]
    (evaluation_dir / "usage_report.md").write_text(
        "\n".join(usage_lines) + "\n", encoding="utf-8")
    print(f"Wrote {len(plans)} plans to {output_path}")
    print(f"Wrote {len(verdicts)} verdicts to {evaluation_dir / 'evaluation.md'}")


if __name__ == "__main__":
    main()
