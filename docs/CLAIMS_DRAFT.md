# CLAIMS (DRAFT: finish and move to the repo root as CLAIMS.md before submitting)

Write only what the files prove. Each claim names the file or run that shows it.

## What works (verify each line before keeping it)
- Relay front door answers describe, submit_order, order_status, deliver (contract check passed, 9/9). Evidence: Sim Hours contract-check run.
- Wednesday Halden Trail run scored 78. Evidence: run id on the submitted debrief; deliveries/ and RELEASES.md.
- Re-delivered tickets return the first answer (src/harness/factory/deliver.py, tests/test_resilience.py).

## Known gaps (disclose all of them; update as they are fixed)
- The Halden refund desk and mold are hard-coded; they were built by hand, not by the harness.
- The Wednesday product had no product repository, issues or per-product commits made by the harness.
- (Fill in after Friday: which parts of the generic app/discovery/change handler exist, and which do not.)
- Cost per delivery was not measured by the harness; Sim Hours measures it when its gateway is used.
- Post-submission fixes (decide-once refund amounts, zero-amount guard) were tested offline only, not in a graded run.
