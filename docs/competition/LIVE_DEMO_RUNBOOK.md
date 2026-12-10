# Batch V: five-minute demo and acceptance runbook

**Status:** Prepared script and verification checklist, **not** evidence that the demo was performed or that production is approved. This is a frozen demonstration of existing features, not a request for new product functionality.

## Safe environment and evidence identity

1. Use a disposable founder account and synthetic business records. Do not use real customers, payments, emails or external provider write access. Never reset another user's workspace.
2. Record the demonstrated Git commit SHA, browser, operating system, local/server runtime mode, and actual model identity. Confirm whether the model is installed and genuine inference is available using Settings and the authenticated model status. A fallback or a simulated response cannot be described as model inference.
3. Start with a clean registered workspace, or with a separately identified synthetic fixture. Tell the viewer which one was used. Check that finance figures are visibly labeled user-recorded and not independently reconciled.
4. Use an already running approved local app. Do **not** deploy, switch paid hardware, change Space visibility, expose a tunnel or promote the 7B candidate for a demo.

## Run of show (five minutes, using existing navigation)

| Elapsed | Screen / action | What the presenter actually verifies |
|---|---|---|
| 0:00–0:35 | Register or sign in; **Overview** | Session-scoped founder identity, workspace selection, and the warning that financial figures are not independently verified. A newly created workspace must not silently inherit a synthetic business's records. |
| 0:35–1:20 | **Finance & Ledger** | Open a synthetic ledger snapshot. Identify the recorded cash and customer/expense sources, show recurring versus one-off cost treatment and invoice statuses. Compare any displayed calculated number against recorded inputs; do not call a discrepancy reconciled without independent evidence. |
| 1:20–2:15 | **Founder Command** | Ask a question using only the synthetic records. Inspect source references and the actual model/fallback status. If inference is unavailable, explicitly show the unavailable state and continue; do not read a fabricated advisory answer. Arithmetic is accepted only from deterministic tools. |
| 2:15–3:10 | **Boardroom** | With genuine model availability, demonstrate adviser arguments, independent challenges, evidence links and a founder decision checkpoint. If any stage fails or lacks evidence, show its review-required state. An adviser recommendation never approves an external action. |
| 3:10–4:00 | **Workflow Studio** | Show a saved, versioned, safe read/calculate/draft workflow, approval review or dry-run, and the durable run history. The invoice-reminder adapter creates a local draft and outbox intent, **not** a delivered email. An uncertain retry keeps the same idempotency key; never dispatch an unknown external effect twice. |
| 4:00–4:35 | **Business Memory / Accountability** | Show a synthetic source excerpt and its citation or the explicit lack of evidence. Inspect a recorded action/outcome distinction. Do not substitute another workspace's data or present a prediction as a verified outcome. |
| 4:35–5:00 | **Settings / evidence** | Demonstrate secure session/logout or account controls, then show exact-head CI receipts and the external NO_GO declaration. State that ZeroGPU-specific availability, real-host security, offsite recovery and independent signoff require separate evidence. |

The sequence may be shortened if a displayed operation is unavailable; **never** turn an unavailable provider, incomplete inference result, or failed review into a claimed success to fit the time.

## Independent acceptance checkpoints

- **Usability:** A real registered founder can open all eleven workspace views without unhandled page errors. Keyboard navigation and aria-current, narrow 390/768px layouts, axe checks and native NVDA speech evidence must be assessed separately. A synthetic DOM accessibility test is not a substitute for native screen-reader observation.
- **Safety:** The demo may read tenant-owned records and draft local intents only. No actual payment, email delivery, model promotion or third-party write is executed. Unknown actions stay denied, approvals remain founder-controlled, and expired/revoked sessions lose access.
- **Financial truth:** The recorded-status-only overdue rule, Decimal calculations, original record IDs, invoice provenance, incomplete/evidence-needed states and isolation of other tenants must agree across dashboard and workflow. Do not use a model's invented number as a ledger total.
- **Reliability:** A duplicate idempotency-key request returns the original run without redispatch. Interrupted running records are quarantined for manual review; they are not silently replayed.
- **Provenance:** Save the exact demonstrated SHA, genuinely measured inference counts (or explicit unavailable state), browser/OS, screenshots or recording, test logs and receipt SHA-256 hashes. Link each assertion to a matching, completed workflow and artifact, not an earlier revision's green status.
- **Release:** The consolidated source-head gate must include successful verification, nine browser configurations, container identity, Windows startup, browser AI feasibility and required artifacts. A cancelled or absent job fails closed. External production gate stays **NO_GO** without independently authenticated hosting, security and recovery evidence.

## Existing executable evidence to inspect

| Behavior | Existing check (exact result must be fetched for the demonstrated SHA) |
|---|---|
| Eleven section navigation | `apps/web/e2e/navigation.spec.ts` |
| Narrow layouts, session expiry, deletion cancel | `apps/web/e2e/batch-o-frontend.spec.ts` |
| Accessibility, keyboard dialogs and pagination | `apps/web/e2e/batch-op-acceptance.spec.ts` |
| Native screen-reader speech | `apps/web/e2e-nvda/speech.spec.ts` and the Windows CI receipt |
| Authenticated real browser/API outage handling | `apps/web/e2e/p1-reliability.spec.ts` |
| Finance workflow, idempotency and manual recovery | `tests/adversarial/test_workflow_finance_quality.py`, `tests/adversarial/test_workflow_idempotency_recovery.py` |
| Real provider identity and bounded Batch S evidence | `docs/BATCH_S_COLLABORATION.md` and the current pinned external run artifacts |
| Production claims and external gates | `scripts/production_acceptance.py`, `scripts/candidate_evidence.py`, `docs/CRITICAL_READINESS_CONTROLS.md` |

## Demo receipt (fill only after observed execution)

- Source SHA / artifact hashes: **NOT RUN**
- Browser / OS / environment: **NOT RUN**
- Real model identifier and full prompt/inference completion counts: **NOT VERIFIED**
- Founder / tenant isolation and session evidence: **NOT RUN**
- Eleven navigation views and accessibility: **CI RECEIPTS PENDING EXACT-HEAD REVIEW**
- Finance, workflow, review-required and no-send checkpoints: **NOT RUN AS ONE COMPLETE DEMO**
- External security, hosting, encrypted offsite restore and independent signoff: **NO_GO**

Do not mark Batch V complete simply because this runbook exists. A demonstrable, witnessed end-to-end founder journey and the exact-head independent evidence remain required.
