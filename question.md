Build the Sunfield ingest-and-merge service
Not started
At a glance
Ship a deployed, idempotent service that merges Sunfield exports into tenant-scoped golden records behind a clean API.

What to hand in
Deployed service URL
Public repo with incremental pushes
README: run steps, assumptions, cuts, data issues, architecture note
AI-usage note in the README (≤150 words)
Limits
140 minutes
Architecture note ≤300 words
Backend only: a minimal admin view, no worklist UI
Take a break between stages whenever you like — your test closes on Dec 27, 2026 · 12:48 PM (Asia/Calcutta time, GMT+5:30).

Before you start
2 hr 20 min on the stage clock, which starts when you select Start stage. It’s a guide — you can always submit what you have.
Not the right moment? Take a break and come back — nothing starts until you select Start stage. Your test closes on Dec 27, 2026 · 12:48 PM.
The 2 hr 20 min clock starts now.
You can read the full brief before starting the clock.

Full brief
Every detail of this stage. “At a glance” is the short version.
Build
Write a backend service that ingests the attached Sunfield Care Plan exports into golden member records.
Running ingest twice (a replay) must not change counts or values.
When two records conflict, merge them by event time, not by file order.
Data model is tenant-scoped. Sunfield is one tenant, and no query may cross tenants.
Endpoints: member lookup by ID, search (care manager, open gap), and prioritised worklist per care manager.
Apply what you learned at kickoff about consent, eligibility, priority and claims.
Health and readiness endpoints, plus a minimal admin/status view (ingest runs, counts).
Use structured logs with no PHI, and keep PHI out of URLs.
Ship a Dockerfile. A k8s manifest is welcome: probes, config, secrets.
Add tests covering priority, merge and replay logic.
What to hand in
Deployed URL on any host.
Public repo with small, frequent pushes.
README: how to run it, your assumptions, what you cut, and a list of data issues you found and how you handled them.
Architecture note in the README (≤300 words): scaling to 5M records per tenant with a queue and backpressure. Say how you would stream ingest within bounded memory, and what your chosen store gives up.
AI-usage note (≤150 words): which tools you used and for what, one AI output you rejected or fixed and how you noticed, and what you did yourself.
Files
members_page_1.json, members_page_2.json: paginated member API export.
recent_claims.json: recent claim events.
metadata.json: field dictionary and API notes.
Stretch (optional)
/metrics endpoint.
Dead-letter handling for bad records.
Audit trail of merges.
Limits
140 minutes. No worklist UI needed.
Sunfield Care Plan is a fictional dual-eligible (D-SNP) health plan with 333,000 members in Arizona and New Mexico. It is a customer of the fictional vendor Atlasyn Health.
Sunfield's care managers phone members to close open quality gaps on two measures, GSD and CBP, before the measure year ends. The plan is rated 3.5 Stars and wants to reach 4.
Today the outreach list is pieced together by hand from separate exports. Andre Nakamura, the Gravity ingestion lead, wants one reliable service that pulls the sources together and serves a trustworthy list to the care-manager app and to future AI agents. The brief leaves a lot unsaid, so ask.
All data is synthetic (IDs look like SYN-M-000123). Do not use any real patient, customer or employer data.
Domain primer

D-SNP: a Medicare Advantage plan for people eligible for both Medicare and Medicaid.
Care gap: a recommended service (e.g. a check-up) the member has not received yet this year.
GSD / CBP: quality measures for blood-sugar control in diabetes and for blood-pressure control.
Stars / HEDIS: CMS plan quality ratings and the measures behind them. Higher ratings bring the plan more revenue.
Golden record / MDM: one trusted, merged record per member, built from several sources (master data management).