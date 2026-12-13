# Campaign Allocator Portfolio

A deterministic Python pipeline for deciding how to allocate campaign budgets across ads and eligible placements. It was built for the HackerRank Orchestrate December 2026 challenge.

## What I Built

- Joined campaign requests to eligible scopes, ads, deliveries, outcome reports, and secondary metric reports.
- Applied evidence cutoffs (`as_of`) so future reports could not influence a decision.
- Calculated primary metrics including cost per outcome, confirmed outcome volume, and net value.
- Checked secondary limits from underlying numerator and denominator counts.
- Applied scope and ad-level spending caps.
- Ranked passing options and reconciled every allocation to the request budget.
- Retrieved completed A/B comparisons and video segment evidence for recommendations.
- Generated 500 JSON-structured campaign plans and per-case traces.
- Added structural, row coverage, JSON, and budget reconciliation validation.

## Output

`output.csv` contains 500 campaign plans with:

- Ad and scope allocations
- Unallocated budget
- Primary and secondary decision metrics
- Creative recommendations
- A/B findings or proposed tests
- Evidence references
- A concise rationale

## Run

The implementation expects the challenge `dataset/` directory at the repository root.

```bash
python3 code/main.py
python3 code/evaluator.py dataset/marketing_requests.csv output.csv
```

The solution has no third-party Python dependencies.

## Validation

- 500 scored requests
- 500 unique case IDs
- 500 generated trace files from the original challenge run
- Valid JSON arrays in every JSON output column
- Allocation plus unallocated budget reconciles to each request budget
- ZIP artifact integrity checks

## Repository Layout

```text
code/
  main.py
  evaluator.py
  evaluation/
    evaluation.md
    usage_report.md
output.csv
```

## Challenge Reference

- [HackerRank Orchestrate challenge repository](https://github.com/interviewstreet/hackerrank-orchestrate-december26)
- [Challenge problem statement](https://github.com/interviewstreet/hackerrank-orchestrate-december26/blob/main/problem_statement.md)

The challenge supplies campaign briefs and SQLite databases. They are intentionally not reproduced here unless separately licensed for redistribution.
