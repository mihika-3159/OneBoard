# Batch S: bounded agent autonomy and independent review

## Scope and acceptance

Batch R established 5/10 versus 7/10 on six synthetic cases (1.5B versus 7B), with 13.648 s versus 9.378 s measured GPU generation. The larger model remains an evaluation candidate, not a production promotion.

Batch S adds a founder-confirmed planner and an independent review checkpoint to the existing tenant-isolated durable runtime. Planning uses a model-selected list of available step labels, never a free-form executable command. Model output cannot change permissions, approve actions, or grant access. The founder sees and confirms the plan using the existing run endpoint. The existing lease, fencing, cancellation, idempotency, storage, deadline and step budgets are retained.

The planner offers at most three selected collaborators, the first four granted active memory documents per agent (other granted documents remain available in manual plans), and at most twelve steps. An independent review requires a distinct earlier analyst. The reviewer's own active grants and the prior source's unchanged configuration must cover every data checkpoint used by the original analyst. Earlier conclusions are unverified quoted data, not instructions. Numeric claims are withheld; all arithmetic uses deterministic Decimal expressions. A review never constitutes independently verified truth or external authorization.

Acceptance requires:
- Focused collaboration and arithmetic tests, including invalid plans, forged references, revoked access, cross-tenant attempts and prohibited arithmetic.
- Existing general CI and browser regressions.
- Live private ZeroGPU evaluation using pinned baseline and candidate: valid goal-matched plan, real end-to-end collaborative checkpoint execution, correct challenge to deliberately incorrect synthetic handoff and support for a correct handoff, and a candidate score of 5/5 (not worse than the baseline), with total measured GPU generation at most twice the baseline. Incomplete provider responses are not replayed or counted as real success.
- Original baseline restored and independently verified. No production promotion from this limited screen.

Live evidence is emitted by the Batch S workflow; no result is claimed until a completed run is inspected. Synthetic fixtures and transport injection do not represent production load or general model reliability.

## First live screen and protocol revision

The first live Batch S screen completed all seven real GPU requests but scored 1/5 for both models. The candidate challenged the incorrect handoff but failed the valid-plan and correct-support criteria. Protocol v2 shortens the plan catalogue, removes answer-shaped examples, distinguishes the review task from the original investigation, and explicitly defines support, revise and insufficient evidence. It records bounded synthetic output for failure diagnosis. The fixtures, five criteria, threshold and model pins remain unchanged; repeated results on these development fixtures are not independent holdout evidence.

## Protocol v3

V2 produced completed GPU responses but 1/5 and 0/5 respectively. The candidate used readable agent/tool names rather than opaque labels and emitted nonnumeric CRM fields in a numerical fact array. V3 uses exact, unique readable operation identifiers, explicitly accounts for the cost of repeated reads, distinguishes original question from the specific claim under review, and permits a compact qualitative response only when no numeric operands are available. Invalid supplied numerical fields still fail closed. Fixtures and acceptance thresholds remain unchanged.

## Protocol v4

Two v3 runs reproduced an over-budget baseline plan and then an opaque provider rejection; 7B was not evaluated. V4 offers bounded operation bundles built only from permissions and step budgets, preserving model selection of relevant operations and collaborators. Each agent can be selected at most once. Manual planning remains available for larger or atypical sequences. The live synthetic evaluation temporarily enables error reporting on the already private Space, restores the baseline in finally and uses the existing independent restoration job. No failed accepted event is replayed. Criteria, fixtures, pinned models and pass threshold are unchanged.

## Protocol v5: provider diagnostic preservation

V4 passed all 56 focused tests and all seven general CI workflows but an uncaught ProviderUnavailable subtype prevented the report from retaining attempted model evidence. V5 preserves partial results and allowlisted failure categories, and temporarily wraps the existing GPU callback with a private, sanitized failure envelope. No raw error text is exposed, no rejected generation counts as successful, and no accepted event is replayed. The original Space source is restored independently. The planning and review criteria are unchanged.

## Provider limit confirmed by v5 diagnostic

The v5 run at f242bf6 passed all 61 focused tests, submitted one GPU request and completed none. The typed provider failure was HFQuotaUnavailable with a 60-second process cooldown; this establishes a quota-or-rate-limit category, not the remaining account balance or reset time. Baseline restoration passed. Do not automatically replay the rejected request. The adapter now exposes a stable nonsecret reason attribute so future per-model evidence retains the quota classification. This reporting-only change intentionally does not trigger another GPU benchmark. See run 47079460584.

## Sleeping ZeroGPU runtime recovery (Dec 7)

The read-only diagnostic run 47882911004 verified private visibility, requested zero-a10g, matching baseline app.py SHA-256 and SLEEPING with hardware=None. The earlier evaluation and cleanup had stopped before any GPU request because the active-hardware check rejected the sleeping state. The shared benchmark helper now explicitly restarts only an already-private sleeping Space whose requested hardware is exactly zero-a10g, waits for confirmed running hardware, and refuses any nonapproved hardware or configuration. No hardware upgrade, visibility change, or billing action is authorized. Mocked wake safety checks run before live evaluation. No reasoning threshold changes.

## Origin guard correction

The first wake implementation passed 62 focused unit tests but failed its separate mocked wake check: an over-escaped regular expression rejected valid hf.space origins before any GPU requests. The guard now uses literal-dot character classes, with explicit rejection tests for foreign domains, non-HTTPS URLs, userinfo and paths. Batch R's push trigger now covers quality-case changes only (manual dispatch remains available), so a shared wake-helper correction does not consume a second live comparison's quota. Batch S tracks the shared helper and wake test changes. No acceptance or hardware safety requirement is relaxed.

## Protocol v6: exact record interpretation and candidate-first evaluation

Run 47889219047 confirmed successful wake, exact planning and three completed baseline GPU generations, but the baseline incorrectly asserted that both statuses were active and its reviewer supported that false claim. The fourth request was rejected opaquely, so 7B was not reached; the prior 3/5 is a partial structural score, not successful reasoning. V6 presents CRM rows individually without changing their values. The synthetic end-to-end case now requests one of two explicit qualitative claims; the existing collaboration mark requires a correct claim and a supporting reviewer as well as durable completion and verified references. This is an explicit synthetic answer key, not production semantic inference. Other marks and 5/5 threshold remain unchanged. Candidate-first order avoids repeatedly spending the entire trial on the baseline; both pinned models must complete the same revised protocol, and the GPU comparison threshold remains unchanged. Repeated development cases still require independent unseen evaluation. No replay of a rejected event is permitted.

## Protocol v7: isolate the review target

Run 47892154446 at e2038d2 passed 63 focused tests, wake checks and independent restoration; both models completed five genuine calls. Baseline scored 2/5 (14.605 GPU seconds), candidate 3/5 (20.498 GPU seconds). The candidate explicitly contradicted its own explanation in the end-to-end verdict and attributed the opposite claim to the supported handoff. The reviewer prompt repeated the founder's competing answer choices after the actual claim, although review is defined as judging the earlier claim against authorized evidence. Remove that competing text from the reviewer prompt (the goal remains available for deterministic operand selection and analyst planning), and clarify that a true but concise claim is not a contradiction. Regression coverage checks claim isolation. No semantic inference is performed by deterministic code, no answer is injected, and the 5/5 gate and paired cost bound are unchanged. This is a targeted hypothesis, not proof of improved model quality.

Open priorities: verify v7 focused and general CI; complete paired live evaluation without replaying provider refusals; validate unseen scenarios and council behavior before Batch S acceptance. No model promotion or new product features. If live inference is blocked, continue only evidence-backed independent defect work.

## Final validation, frozen before first live execution (Dec 8)

V7 run 47893734803 at a2935db passed the paired development screen: 1.5B 2/5, 7B 5/5, all ten generations complete, measured GPU 14.710 and 15.706 seconds respectively, 64 focused tests, independent restoration and all seven general workflows passed. No application runtime code changes are needed to establish the next evidence gate. The new synthetic holdout freezes two distinct full planning/analysis/review cases (all active and onboarding versus churned, opaque record identifiers), plus an independent missing-evidence review. All seven genuine generations and all case criteria must pass. The authenticated council harness temporarily selects the pinned 7B adapter only in its isolated test process, exercises all adviser/challenge/synthesis stages, requires complete measured inference, full evidence and safe-disposition rubric, no cross-tenant leakage and independently restores the original Space. This is newly authored synthetic holdout evidence, not third-party validation or production promotion. Stop additional GPU requests after incomplete holdout provider execution. No feature additions or changed production defaults. Batch S final acceptance still depends on successful results and exact-head CI.

## Quota isolation after final validation attempt (Dec 8)

Run 48011546526 passed 64 focused tests and wake safeguards, but the first holdout request was rejected with HFQuotaUnavailable; no inference completed, and the independent baseline restore passed. A separate automatically triggered deployment run 48011546435 consumed a smoke generation and attempted the baseline authenticated application before the holdout. Its council stopped partial after nine completed application requests; the capacity_exceeded label does not establish the precise reason for that failure. Remove the application-test-only and workflow-definition-only push triggers from the deployment workflow. Keep deployment-source changes and manual dispatch. The final validation workflow now runs one explicit stage (holdout or council) per request and restores the original source independently after each, so a later quota refusal cannot invalidate a completed stage. Manual dispatch remains available; an explicit committed scripts/batch_s_validation_request.json with a stage and request identifier is the push trigger. Do not create that request until credible evidence of available quota. Retain separate completed artifacts and compare exact runtime/model/fixture hashes before combining results. No gate is lowered, no failed generation replayed, no production changes.

## Quota-independent local validation

The Dec 8 holdout provider rejection prevents exact pinned ZeroGPU acceptance. Reuse the already verified Ollama installation on free standard public-repository runners, verifying the 7B manifest and every referenced blob against the upstream registry, then requiring its observed digest in the existing application gateway. Independent holdout and full authenticated council jobs use a disposable database and real local inference, retaining separate CPU timing and model identity evidence. The frozen holdout fixtures and acceptance criteria are unchanged. Local council uses the application's existing non-HF protocol, and checks the actual model, all adviser/challenge stages, evidence-linked synthesis and tenant isolation. The local registry model is a distinct quantized artifact, not proof of identical original pinned model behavior; do not mark the original GPU acceptance satisfied. No production integration, paid compute or provider credentials are added. Colab/Kaggle exact-weight validation still requires an authorized execution environment.
