# AGI core: research notes

Checked: 2026-11-21. Scope: the resilience and runner decisions behind the
file-based runner (`src/warnetech_core/inbox.py`, `core/runner.py`).

Each recommendation lists its sources with the date I checked them. Where a
source is undated, the excerpt I read did not show a date, and I say so.
"Corroborated" means two independent sources agree. A same-vendor pair counts
as one source for that purpose.

---

## R1. Retry transient failures with exponential backoff and full jitter

Only for idempotent calls. Non-idempotent goals get one attempt.

- **[1] AWS Architecture Blog, "Exponential Backoff and Jitter".**
  https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/
  Originally published 2015. The page I read is the current version, checked
  2026-11-21. Finding: full jitter does the least total work and gives the
  lowest server load, at the cost of a slightly longer total time. Plain
  exponential backoff without jitter is the worst of the variants measured.
- **[2] Google SRE Book, ch. 22 "Addressing Cascading Failures".**
  https://sre.google/sre-book/addressing-cascading-failures/
  Online edition, checked 2026-11-21. Finding: "Always use randomized
  exponential backoff when scheduling retries." Without randomization, retries
  bunch together and amplify.

**Status:** corroborated (independent: AWS engineering blog and Google SRE).
No newer source contradicting it was found.

**Implementation:** `warnetech_core.resilience.RetryPolicy` already implements
this (full jitter, cap, `retry_after` override). The runner reuses it.

---

## R2. A server's retry guidance overrides local backoff

- **[1] GitHub REST API docs, "Rate limits for the REST API".**
  https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api
  Checked 2026-11-21 (page shows `apiVersion=2026-03-10`). Finding: if
  `retry-after` is present, wait that many seconds. If
  `x-ratelimit-remaining` is `0`, wait until `x-ratelimit-reset`. Otherwise wait
  at least one minute, and back off exponentially after each failure.
- **[2] Microsoft Learn, "GitHub API rate limit exceeded" (Dev Proxy docs).**
  https://learn.microsoft.com/en-us/microsoft-cloud/dev/dev-proxy/concepts/github-api-rate-limit-exceeded
  Excerpt read 2026-11-21, no date shown. Finding: same precedence as [1]
  (`retry-after` first, then at least one minute, then exponential).

**Status:** corroborated. Note that [2] is a secondary restatement of GitHub's
guidance, so the primary source is [1].

**Conflict with R1, and how it is resolved.** AWS says to add jitter to
every retry. GitHub says to wait exactly `retry-after` seconds. These are
compatible if jitter applies only when the server gives no hint. That is how
`RetryPolicy.delay_for` already behaves: `retry_after` wins, and jitter applies
otherwise.

---

## R3. Cap retry amplification

- **[1] Google SRE Book, ch. 21 "Handling Overload".**
  https://sre.google/sre-book/handling-overload/
  Checked 2026-11-21. Finding: a per-request attempt cap (three in the
  book's example), a per-client retry budget (10% of requests in the example,
  which cuts worst-case amplification from about 3x to about 1.1x), and retries
  only at the layer directly above the one that rejected the request.
- **[2] Google SRE Book, ch. 22.**
  https://sre.google/sre-book/addressing-cascading-failures/
  Checked 2026-11-21. Finding: a server-wide retry budget is one option (the
  example is 60 retries per minute per process).

**Status:** one primary source (Google SRE, two chapters). A secondary article
(sujeet.pro, "Graceful Degradation") restates the Google numbers. I did not
count it as independent. **Independent second source still outstanding.**

**Decision:** implement only the per-job attempt cap now
(`WARNETECH_INBOX_MAX_ATTEMPTS`). A shared budget is only worth building once
several jobs run in parallel, which the runner does not do yet.

---

## R4. Use Cloudflare only where it removes weight

Using a Cloudflare service adds a bill and an account dependency. Each service
below is used only if it replaces code we would otherwise write and run.

- **Workers Queues.** Pricing page, checked 2026-11-21:
  https://developers.cloudflare.com/workers/platform/pricing/
  Finding: a message costs about three operations (write, read, delete). Each
  retry costs one more read. After maximum retries (default 3) the message goes
  to a dead-letter queue.
  Limits page, checked 2026-11-21:
  https://developers.cloudflare.com/workers/platform/limits/
  Finding: queue consumer invocations have a 15-minute wall-time limit.
  **Status:** both sources are Cloudflare's own docs, so this is one vendor's
  account of itself. Good enough for a design decision, not for cross-checking
  a price.
- **Durable Objects.** Pricing page, checked 2026-11-21:
  https://developers.cloudflare.com/durable-objects/platform/pricing/
  Finding: billed on wall-clock duration while active and not hibernated.
  SQLite-backed storage is recommended for new classes. Limits page
  (same URL as above): alarm handlers get 15 minutes.
  **Status:** one vendor, two pages.
- **Workers free plan limits:** 100,000 requests per day and 10 ms CPU per
  invocation (pricing and limits pages above).

**Decision:** no Cloudflare calls in this change. The handoff's open question
was answered: `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` are unset in
this environment, so the Cloudflare parts stay as configured stubs. The file
inbox comes first. A Queue-backed inbox is a later option, once a Worker can
reach the host.

---

## R5. GitHub API use follows the R2 rules

Any GitHub client must honor `retry-after` and `x-ratelimit-reset` before it
applies its own backoff (see R2). A community discussion quotes limits of 5,000
authenticated REST requests per hour, but that page is not authoritative and is
not dated, so it is not relied on here. Read the current number from the REST
rate-limit endpoint at runtime rather than hard-coding it.

---

## Conflicts found

| Topic | Source A | Source B | Resolution |
|---|---|---|---|
| Workers CPU limit, paid plan | Cloudflare limits page: 5 minutes | Third-party CDN blog (2026): "30 seconds default" | Use Cloudflare's page. The blog is secondary and disagrees with the primary source. |
| Retry jitter | AWS: jitter every retry | GitHub: wait exactly `retry-after` | Jitter only when the server gives no hint (R2). |
| Retry budget size | Google SRE: 10% per client | No second source | The 10% is an example in the book, not a standard. Not implemented. |

---

## Gaps

- The file-based inbox layout (pending, processing, done, failed) is a design
  choice, not something I checked against an external source.
- The handoff goal says "cross-verified data sources". That is not implemented
  in this change.
- Only one independent source supports the retry budget (R3).
