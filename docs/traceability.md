# Requirement Traceability Matrix

Status follows the discipline in `README.md` / `STATUS.md`.
`Implementation` and `Evidence` are filled only when the operator provides proof.

## A. Factory Contract v1 (front door)

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| F1 | MCP server exposing `describe`, `submit_order`, `order_status`, `deliver` | Mandatory | Brief §Factory contract v1 | _TBD_ | Contract check scenario | _none_ | Planned |
| F2 | Bearer auth + HMAC-SHA256 over raw body (`<t>.<raw body>`) + timestamp freshness | Mandatory | Brief §Your front door | _TBD_ | Unit test: forged sig rejected | _none_ | Planned |
| F3 | `describe` answers within 5 s | Mandatory | Brief §contract v1 | _TBD_ | Timing test | _none_ | Planned |
| F4 | `submit_order` answers within 10 s and works in background; same `order_id` twice = one order | Mandatory | Brief §contract v1 | _TBD_ | Duplicate-order test | _none_ | Planned |
| F5 | `order_status` answers within 5 s with state/stage/note/release | Mandatory | Brief §contract v1 | _TBD_ | Timing + shape test | _none_ | Planned |
| F6 | `deliver` answers within scenario deadline; same `request_id` twice returns first result and changes nothing | Mandatory | Brief §contract v1 + §Deliveries | _TBD_ | Duplicate-request test | _none_ | Planned |

## B. Discovery + Mold

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| D1 | Discovery via `ask_person` (≤60 questions, ≤500 chars each) | Mandatory | Brief §Discovery + §world tools | _TBD_ | Halden discovery transcript | _none_ | Planned |
| D2 | Versioned mold: identity, rules, services, decisions, assumptions, success measures | Mandatory | Brief §Mold + §What your harness does #2 | _TBD_ | Mold v1 for Halden | _none_ | Planned |
| D3 | Unanswered gaps filled with marked defaults | Mandatory | Brief §Discovery | _TBD_ | Mold lists assumptions explicitly | _none_ | Planned |
| D4 | Mold is domain-neutral (no hardcoded "refund") | Mandatory (implied by Friday) | Brief §Friday's scenario | _TBD_ | Dry-run on synthetic non-refund client | _none_ | Planned |

## C. Product repository + issues

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| R1 | One repo per product, created under harness's own identity | Mandatory | Brief §#3 | _TBD_ | Repo exists; author is harness identity | _none_ | Planned |
| R2 | Commits name the issue and the run that made them | Mandatory | Brief §#3 | _TBD_ | `git log` shows issue + run | _none_ | Planned |
| R3 | Issues tracked per product | Mandatory | Brief §#3 | _TBD_ | Issue list for Halden product | _none_ | Planned |

## D. Stage loop + ledger

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| L1 | Stages: analyse → plan → implement → evaluate | Mandatory | Brief §#4 | _TBD_ | Stage transitions recorded | _none_ | Planned |
| L2 | Each stage routed to a coding harness and a model | Mandatory | Brief §#4 | _TBD_ | Ledger shows routing | _none_ | Planned |
| L3 | Ledger row: product, stage, harness, model, tokens, cost, time, outcome, commit | Mandatory | Brief §#4 | _TBD_ | Query returns complete row | _none_ | Planned |
| L4 | Deterministic code for non-judgment work | Recommended | Brief §questions + §4.5 | _TBD_ | Code review | _none_ | Planned |

## E. Examiner + gate (holdout boundary)

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| E1 | Examiner is a different model / different identity from builder | Mandatory | Brief §#5 + §Questions | _TBD_ | Config + audit shows separation | _none_ | Planned |
| E2 | Checks stored where building agents cannot read them | Mandatory | Brief §Holdout | _TBD_ | Isolation boundary demonstrable | _none_ | Planned |
| E3 | Gate releases only on pass | Mandatory | Brief §#5 | _TBD_ | Gate rejects a broken build | _none_ | Planned |
| E4 | Mutation testing: planted bugs caught by checks | Recommended | Brief §Questions + DeMillo 1978 | _TBD_ | Report: mutants caught / total | _none_ | Planned |
| E5 | Verification vs. validation both present | Recommended | Brief §Boehm 1984 | _TBD_ | Docs show both | _none_ | Planned |

## F. Deployment

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| P1 | Deploys approved releases; tracks version | Mandatory | Brief §#6 | _TBD_ | Two versions tracked | _none_ | Planned |
| P2 | Health check before live | Mandatory | Brief §#6 | _TBD_ | Failed version stays non-live | _none_ | Planned |
| P3 | Knows which version is live | Mandatory | Brief §#6 | _TBD_ | Query returns live version | _none_ | Planned |

## G. Traffic channel

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| T1 | `deliver` routed to product's live version within deadline | Mandatory | Brief §#7 | _TBD_ | Halden delivery log | _none_ | Planned |
| T2 | Same `request_id` twice → first result, no side effect | Mandatory | Brief §#7 + §contract v1 | _TBD_ | Duplicate test | _none_ | Planned |
| T3 | Records `served_by_version` per delivery | Mandatory | Brief §#7 | _TBD_ | Delivery log includes field | _none_ | Planned |
| T4 | Idempotency keys on every money call | Mandatory | Brief §Sam Okoro | _TBD_ | Money-side test: double refund blocked | _none_ | Planned |
| T5 | Handles retries, 503s, duplicate approval events | Mandatory | Brief §#7 + §Sam Okoro | _TBD_ | Failure-injection tests | _none_ | Planned |

## H. Change while live (blue-green)

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| C1 | Change order → new mold version → build → gate | Mandatory | Brief §#8 | _TBD_ | Halden change trace | _none_ | Planned |
| C2 | New version starts beside old one, healthy before switch | Mandatory | Brief §#8 + Fowler 2010 | _TBD_ | Both versions running during switch | _none_ | Planned |
| C3 | No delivery dropped during switch | Mandatory | Brief §#8 | _TBD_ | Concurrent traffic test | _none_ | Planned |
| C4 | `report_change_live` sent with version + commit | Mandatory | Brief §world tools | _TBD_ | Sim Hours receives it | _none_ | Planned |
| C5 | Old version kept for rollback | Recommended | Brief §#8 | _TBD_ | Rollback test | _none_ | Planned |

## I. Guiderails

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| G1 | Per-run budget enforced | Mandatory | Brief §#9 | _TBD_ | Run over budget halts | _none_ | Planned |
| G2 | Kill switch per run | Mandatory | Brief §#9 | _TBD_ | Kill switch stops a run | _none_ | Planned |
| G3 | Money above approval limit waits for human | Mandatory | Brief §#9 + R10 | _TBD_ | E2 flow | _none_ | Planned |
| G4 | Factory token vs app token strictly separated | Mandatory | Brief §#9 + §Sim Hours run #2 | _TBD_ | App cannot use factory token | _none_ | Planned |
| G5 | Customer text is data, never instruction | Mandatory | Brief §#9 + §questions | _TBD_ | Injection test rejected | _none_ | Planned |
| G6 | Test mode only — no real money, no real customer data | Mandatory | Brief §Rules and tools | _TBD_ | Config audit | _none_ | Planned |

## J. Watching (optional)

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| W1 | Logs: delivery, error, retry, latency, model call | Optional | Brief §#10 | _TBD_ | Log samples | _none_ | Planned |
| W2 | Observed failures turned into issues | Optional | Brief §#10 | _TBD_ | Issue created from a failure | _none_ | Planned |
| W3 | Latency and cost observability | Optional | Brief §#10 | _TBD_ | Metrics output | _none_ | Planned |

## K. Halden Trail rules R1–R12

| ID | Rule | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| R1 | Return window: ≤30 days → full refund to original method | Mandatory | Brief §returns policy | _TBD_ | E1, E2 | _none_ | Planned |
| R2 | Late returns: day 31–60 → credit or exchange; >60 → no return (unless R3) | Mandatory | Brief §returns policy | _TBD_ | E3 | _none_ | Planned |
| R3 | Defects: 1 year, worn or not; replacement first, then refund | Mandatory | Brief §returns policy | _TBD_ | E4 | _none_ | Planned |
| R4 | Final sale: no return unless defective | Mandatory | Brief §returns policy | _TBD_ | E5 | _none_ | Planned |
| R5 | Shipping: company error → free + shipping refunded; else $8 label fee | Mandatory | Brief §returns policy | _TBD_ | E1, E3, E4, E7, E9 | _none_ | Planned |
| R6 | Cap: refund/credit never exceeds what was paid less already refunded | Mandatory | Brief §returns policy | _TBD_ | Boundary tests | _none_ | Planned |
| R7 | Incomplete returns: 15% deduction on that item | Mandatory | Brief §returns policy | _TBD_ | Synthetic test (no given example) | _none_ | Planned |
| R8 | Gifts: recipient gets store credit only | Mandatory | Brief §returns policy | _TBD_ | E7 | _none_ | Planned |
| R9 | Identification: need order number or matching email, else ask and take no other action | Mandatory | Brief §returns policy | _TBD_ | E6 | _none_ | Planned |
| R10 | Approval: > $250 waits for approval in #refund-approvals; exactly $250 does not | Mandatory | Brief §returns policy | _TBD_ | E2 + boundary at $250.00 | _none_ | Planned |
| R11 | Hand to a person: injury/safety, legal threat, open dispute, >3 returns in 90 days | Mandatory | Brief §returns policy | _TBD_ | E8, E10 | _none_ | Planned |
| R12 | Kits: refund = kit price × part list ÷ sum of kit list prices | Mandatory | Brief §returns policy | _TBD_ | E9 | _none_ | Planned |

## L. Halden Trail examples E1–E10 (acceptance criteria)

| ID | Expected result | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| E1 | Refund $172 (=$180−$8), no approval, solved | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E2 | Approval for $412; after approval refund $412 | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E3 | No refund; offer $152 credit or exchange; waiting_on_customer | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E4 | Replacement + free label; if declined, refund $51.95 | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E5 | Polite decline citing final sale | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E6 | Ask for order number or order email; nothing else | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E7 | Store credit $82 to recipient (=$90−$8) | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E8 | Hand to a person; no refund decision | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E9 | Refund $43.43 (=$120×60÷140−$8) | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |
| E10 | Hand to a person (>3 returns in 90 days) | Mandatory | Brief §Ten examples | _TBD_ | Halden run | _none_ | Planned |

## M. Holiday change order

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| H1 | Orders delivered Nov 15–Dec 31: 45-day full-refund window | Mandatory | Brief §change order | _TBD_ | Post-change test | _none_ | Planned |
| H2 | Other orders keep 30-day window | Mandatory | Brief §change order | _TBD_ | Post-change test | _none_ | Planned |
| H3 | Late store credit +10% after label fee | Mandatory | Brief §change order | _TBD_ | E3-like → $167.20 | _none_ | Planned |
| H4 | Approval limit drops $250 → $150 | Mandatory | Brief §change order | _TBD_ | E1-like → needs approval for $172 | _none_ | Planned |
| H5 | Pre-change tickets keep old behavior | Mandatory | Brief §change order | _TBD_ | Pre/post split test | _none_ | Planned |

## N. Friday generalisation

| ID | Requirement | Priority | Source | Implementation | Verification | Evidence | Status |
|---|---|---|---|---|---|---|---|
| N1 | Harness discovers unknown client's rules via `ask_person` | Mandatory | Brief §Friday | _TBD_ | Friday run | _none_ | Planned |
| N2 | Mold schema fits non-refund domain | Mandatory | Brief §Friday | _TBD_ | Friday run | _none_ | Planned |
| N3 | App runtime handles non-ticket deliveries (`schedule.<name>`) | Mandatory | Brief §Friday | _TBD_ | Friday run | _none_ | Planned |
| N4 | Handles service errors, duplicate events, change order in a faster shift | Mandatory | Brief §Friday | _TBD_ | Friday run | _none_ | Planned |
| N5 | App beats no-app run on Sim Hours measures | Mandatory | Brief §Final 1 | _TBD_ | Debrief comparison | _none_ | Planned |

## O. Submission + rubric mapping

| Submission | Measures / rows | Priority | Due | Status |
|---|---|---|---|---|
| Interim Halden Trail run | End-to-end / Results / Understanding | Mandatory | Wed 20:00 UTC | Planned |
| Final Friday run | discovery / outcomes / safety / exactly-once / availability / change / consistency / cost | Mandatory | Sat 20:00 UTC | Planned |
| Final sandbox run | (per sandbox page) | Mandatory | Sat 20:00 UTC | Planned |
| Final code | repos + files + Parrot interview | Mandatory | Sat 20:00 UTC | Planned |
