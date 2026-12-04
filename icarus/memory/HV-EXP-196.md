# HV-EXP-196 — Independent reviewer assessed the submission instead of inspecting the work

**Date:** 2026-12-04  
**Proposed by:** Michael  
**Executed / recorded by:** ChatGPT / GPT-6

The reviewer initially misunderstood NOT-28, then assessed NOT-19 and NOT-30 primarily from Notion descriptions. It marked NOT-30 PARTIAL because Buffer state had not been checked, despite an authorised Buffer connector being available. Michael had to correct the task interpretation and direct the reviewer to inspect Buffer. This was a failure of independent review.

After explicit authorisation, the reviewer inspected both active Buffer account contexts, identified the HumanVibe organisation and its Instagram, Facebook and Threads channels, then read the scheduled posts for 5–7 December 2026. It matched all three exact post IDs from NOT-30 and checked channel, scheduled status, due time, asset URL, full caption, publishing_error and the two pre-existing 5 December posts. All three new posts were present with status scheduled and no publishing errors. NOT-30 was upgraded from PARTIAL to PASS. Actual image contents and Grok authorship were not established by the Buffer readback.

**Reviewer failure:** The reviewer assessed the report about the work instead of proactively inspecting the work in its authoritative system. It did not use the authorised native Buffer read route until Michael directed it to do so.

**Required procedure:** (1) Establish the actual requested outcome and acceptance criteria. (2) Distinguish discussion/task creation from implementation/delivery. (3) Treat the submitted task record as an index, not proof. (4) Identify and inspect the authoritative system through an authorised read-only route. (5) Match stable IDs, destination/channel, status, timestamps, full content and assets. (6) Check preservation claims against existing state. (7) Inspect rendered media when visual quality is part of acceptance; an asset URL alone is insufficient. (8) Separate verified facts from unverified authorship. (9) Score only after verification and state the evidence. (10) Do not declare a result unverifiable before checking available native connectors.

**Reusable principle:** Review the work, not the report about the work. The user should not have to identify obvious evidence sources or guide the reviewer through basic verification.

**Evidence:** Buffer account-context and post-list readback, Composio logs `log_MgJHxTyhIOun` and `log_mZRsaHXqGLjO`. Cost: EUR 0. Confidence: high for reviewer failure and scheduling state; image contents and authorship remain unverified.
