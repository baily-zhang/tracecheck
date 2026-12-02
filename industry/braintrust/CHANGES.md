# Changes Applied from `REVIEW.md`

Based on `industry/braintrust/REVIEW.md` (`VERDICT: FIX`, dated `2026-12-01`). No new traffic was sent; all numerical results were confirmed by the reviewer and left unchanged. Only `RESULT.md` was revised, and this changelog was added.

## Required Fixes (VERDICT items)

1. **Finding 3 multiplier range (`WRONG` in heading, dual-root, and nested parent–child bullets)**
   - **Reviewer item:** Heading stated `1.83×–2.00×`, dual-root stated `1.8399×–2.0020×`, and nested parent–child stated `1.8274×–2.0000×`, omitting the 1h/mixed cache-write rows in §2.1 (`1.2429×`, `1.3341×`, `1.2345×`).
   - **Change in `RESULT.md`:**
     - Updated Finding 3 heading to report both single-span and ground-truth framing: `~2× single-span cost, or 1.23×–2.00× of ground truth across tested scenarios`.
     - Updated the Dual-root bullet to `1.2429×–2.0020×` of ground truth (explicitly breaking out `1.8399×–2.0020×` on 5m-cache/thinking scenarios vs. `1.2429×` / `1.3341×` on `cache_write_1h` / `cache_write_mixed` where OTLP 1h underbilling partially offsets 2× span duplication).
     - Updated the Nested parent–child bullet to `1.2345×–2.0000×` of ground truth (breaking out `1.8274×–2.0000×` vs. `1.2345×` on `cache_write_1h`).

2. **Finding 3 mixed native + OTLP `ANTHROPIC_OPEN_TELEMETRY=false` claim (epistemic label)**
   - **Reviewer item:** The sentence ending `unless ANTHROPIC_OPEN_TELEMETRY=false is set` implied direct measurement on the mixed `wrap_anthropic` + OTLP setup, whereas `ANTHROPIC_OPEN_TELEMETRY=false` was only probed on the OpenLLMetry/OpenLIT controls.
   - **Change in `RESULT.md`:** Split the measured duplication result (`1.9962×` **(measured)**) from the `ANTHROPIC_OPEN_TELEMETRY=false` mitigation, marking the latter **(inferred from the `openllmetry`/`openlit` SDK-OTel-off controls; not separately probed with `wrap_anthropic` + OTLP)**.

3. **Ambiguous cross-references to root `README.md` findings**
   - **Reviewer item:** References such as `#2`, `#4`, `#13`, `#14`, `#18`, `#19`, `#25`, `tracecheck Finding #24`, and `Finding #8` / `#13` / `#29` / `#36` could be confused with `RESULT.md`'s own Findings 1–8.
   - **Change in `RESULT.md`:** Prefixed every root-README finding reference across §2.1, §2.2, §2.3, and §3 (Findings 1, 2, 5, 6, 7) with `README #N` (e.g., `README #2`, `README #4`, `README #8`, `README #13`, `README #14`, `README #17`, `README #18`, `README #19`, `README #24`, `README #25`, `README #29`, `README #36`, `README #37`).

## Optional Nits & Clarifications Addressed

4. **§2.2 & §2.3 OpenLLMetry reasoning rows (`completion_reasoning_tokens=0` vs. unset on span)**
   - **Reviewer item:** On `responses/reasoning` (§2.2) and `generate/thinking` (§2.3) for `openllmetry`, the table said `completion_reasoning_tokens=0`, whereas the key is absent at span level and `0` only appears in `summary`.
   - **Change in `RESULT.md`:** Updated both table rows to match Finding 6: `` `metrics.reasoning_tokens=640`; `completion_reasoning_tokens` unset on span (`0` in `summary`) ``.

5. **Finding 8 official documentation citation**
   - **Reviewer item:** Braintrust docs explicitly state that OTel span events are stored as separate log rows; cite the docs so readers do not treat it as an ingestion bug.
   - **Change in `RESULT.md`:** Added a bullet citing <https://docs.braintrust.dev/integrations/sdk-integrations/opentelemetry/send-traces-and-logs> noting this is documented intentional behavior (`"OpenTelemetry span events ... are also stored as separate log rows"`), not an ingestion bug.

6. **Finding 2 native TTL-split metric-key split**
   - **Reviewer item:** Note that on the native TTL-split path (`cache_write_1h`, `cache_write_mixed`), `wrap_anthropic` writes `prompt_cache_creation_{5m,1h}_tokens` without populating `metrics.prompt_cache_creation_tokens` (`0` in `summary`), whereas OTLP writes only `metrics.prompt_cache_creation_tokens`.
   - **Change in `RESULT.md`:** Added this measured observation and inferred dashboard-summing caveat to Finding 2's first bullet.

7. **§1 automatic project creation on first OTLP span**
   - **Reviewer item:** Not re-verifiable once the `tracecheck` project already existed and not archived in `raw_results.json`; mark as inferred or cite source.
   - **Change in `RESULT.md`:** Revised the bullet in §1 to cite Braintrust's OTLP send-traces docs and label the initial smoke observation as **(inferred / unarchived initial smoke observation)**.

8. **Finding 2 cross-directory SDK install-conflict comparison**
   - **Reviewer item:** Clarify which part was measured here vs. cited from other `industry/` evaluations.
   - **Change in `RESULT.md`:** Explicitly cited `README #17` (OpenLIT, also observed in §1 venv setup) and `README #37` (Grafana `agento11y`) and labeled the sentence **(measured for Braintrust and OpenLIT here; Grafana `agento11y` cited from README #37)**.

## Raw Files & Hygiene Check

- `REVIEW.md` confirmed `0` API keys, `0` org names, `0` email addresses, and `0` local home paths across `industry/braintrust/`; no raw files required scrubbing.
- Re-verified with a grep scan across `industry/braintrust/` after editing `RESULT.md` and writing `CHANGES.md`.
