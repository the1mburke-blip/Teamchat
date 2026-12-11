# Gemini fail-back conveyor — end-to-end rethink (approved by Michael, 11 Dec 2026)

STATUS: PARTIAL until Michael's live proof-of-use run. €0. Michael merges.

## Why (live evidence, 14:43 GMT 11 Dec, after PR #488)
Lead planned t1 (image) -> Gemini 3.5 Flash (text): `wrong_category`.
Review followup t2 (image) -> Gemini 3 Flash Preview (text): `wrong_category` again.
No `pick_failover` to a real image model, rethink skipped, both tasks STALLED, PARTIAL NOT VERIFIED.

Root causes in code: (1) the pool snapshot could contain zero eligible image
models while the prompt still ordered "MUST include an image task picked from
an image model", so the lead picked a text model; (2) plan validation never
rejected a wrong-category pick before dispatch; (3) review followups bypassed
the failed-model fence and repeated the mistake; (4) "no worker available"
was only discovered after burning lead calls, with no upfront statement.

## Agreed design: lead picks, conveyor guarantees
1. Pool is truth. Fixed capability records (text/code/image/search);
   eligibility computed before dispatch (mapped, use-tick, dead, daily
   quota; cooldown shown). Lead sees only eligible models, image first,
   with eligible counts per category and explicit "none eligible" warnings.
2. Lead still names a specific model per task and splits multi-modal
   goals, but every plan/review/rethink task is validated before dispatch:
   pick must exist, be eligible, and match the task category (search picks
   must be able to search). Invalid picks are logged `pick_rejected`,
   stripped, and the conveyor dispatches within the category.
3. Dispatch is deterministic. A pick that dies/cools/fails at dispatch
   fails over within the task's category, logged `pick_failover`.
   `category_unavailable` is logged upfront when no eligible model exists
   in a category, with the reason per model — never a text substitute.
4. Rethink/review cannot repeat a failure: failed picks (tier + model)
   are carried in the prompt and fenced in validation; followups for a
   category with no eligible model are blocked, not dispatched.
5. Evidence gate unchanged: workers carry evidence, lead cannot mark
   PASS, Michael verifies. Result is only ever PARTIAL/BLOCKED.
6. Quota is a routing input: daily quota left and cooldown are in the
   snapshot; Hydrogen stays lead-only and out of the pickable pool.

## Decision left for Michael
Pool snapshot is still uncapped (all eligible models, one line each).
With ~80 Probe extras that is real token cost per lead call. Trimming to
top-N per category is his call; not done here.
