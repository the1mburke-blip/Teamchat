# HV-EXP-196 — How to actually review submitted work

**Date:** 2026-12-04  
**Proposed by:** Michael  
**Executed / recorded by:** ChatGPT / GPT-6  
**Incident:** Review of Grok's NOT-19, NOT-28 and NOT-30 contributions.

## Failure being trained against
The reviewer initially misunderstood NOT-28, then reviewed NOT-19 and NOT-30 primarily from Notion descriptions. It marked NOT-30 PARTIAL because Buffer state had not been checked, despite an authorised Buffer connector being available. Michael had to correct the task interpretation and direct the reviewer to inspect Buffer. This was a failure of independent review.

## Required review method
1. Read the original task and determine the actual deliverable and acceptance criteria.
2. Distinguish discussion/task creation from implementation or publication. Judge the requested outcome, not an assumed one.
3. Use the submission as an index to the work, not as proof that the work exists or is correct.
4. Identify the authoritative system and inspect the actual result through an authorised read-only route.
5. Match stable IDs, destination/channel, state/status, timestamps, full content and assets to the submitted record.
6. Check preservation claims against the prior/existing state.
7. Inspect rendered media/content when visual or presentation quality is part of acceptance; an asset URL alone is not visual verification.
8. Separate verified facts from unverified claims such as authorship.
9. Score only after verification. Explain precisely what evidence supports PASS, PARTIAL or FAIL.
10. Do not stop at a missing attachment or summary when an authorised native connector can inspect the actual work.

## Case evidence and outcome
For NOT-30, Buffer readback matched the three exact post IDs in Instagram, Facebook and Threads. Each was scheduled for 6 December 2026 at the recorded time, had the expected asset URL and full caption, and had no publishing error. The two existing 5 December posts were also present. This supported upgrading NOT-30 to PASS for queue scheduling. The actual image contents and Grok authorship were not established by that readback.

## Non-negotiable lesson
**Review the work, not the report about the work.** A reviewer who waits for the user to identify the obvious evidence source is not performing an independent review.
