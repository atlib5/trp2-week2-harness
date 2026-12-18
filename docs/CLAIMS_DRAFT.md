# CLAIMS (DRAFT: finish and move to the repo root as CLAIMS.md before submitting)

Write only what the files prove. Each claim names the file or run that shows it.

## What works (verify each line before keeping it)
- Relay front door answers describe, submit_order, order_status, deliver (contract check passed, 9/9). Evidence: Sim Hours contract-check run.
- Wednesday Halden Trail run scored 78. Evidence: run id on the submitted debrief; deliveries/ and RELEASES.md.
- Re-delivered tickets return the first answer (src/harness/factory/deliver.py, tests/test_resilience.py).

## Known gaps (disclose all of them; update as they are fixed)
- The Halden refund desk and mold are hard-coded; they were built by hand, not by the harness.
- The Wednesday product had no product repository, issues or per-product commits made by the harness.
- Generic path (any client but Halden): discovery, mold, generic app and change handler exist and are tested
  with fakes and a fake-world subprocess test; they were not run against a real unseen world before Friday.
- The gate for generic products checks health only; there are no hidden holdout checks.
- Arithmetic and date rules in the generic app are applied by the model, not by checked code.
- Product repositories: for generic (non-Halden) products the harness creates `products/<product_id>/` (own git repo) with
  `mold.json`, `RELEASE.md`, an issue file per version and a commit naming the issue, run and order, tagged vN.0.0.
  The repo holds the mold, not generated source code (the app is the harness's generic app). Issues are files, not a
  hosted tracker. Repos are local unless PRODUCT_GIT_REMOTE is set. The Halden Trail interim product had none.
- (Update this list after Friday's runs.)
- Cost per delivery was not measured by the harness; Sim Hours measures it when its gateway is used.
- Post-submission fixes (decide-once refund amounts, zero-amount guard) were tested offline only, not in a graded run.
