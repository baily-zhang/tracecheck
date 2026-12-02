# Arize AX: Changes Applied from `REVIEW.md`

Applied on 2026-12-01 in response to `REVIEW.md` (`VERDICT: FIX`). No traffic was re-run; all required numbers were already measured in `REVIEW.md` / `review_extra.json` and the existing raw files.

## Reviewer Items Addressed

1. **Finding 7 (`WRONG` detail on `input.value` length) — Fixed in `RESULT.md` (Section 3, Finding 7).**
   - Replaced the single `"8,849-byte ... across all tested OpenInference spans"` figure with per-provider serialized lengths: **8,849** chars (Gemini), **8,818** chars (OpenAI), and **8,955** chars (Anthropic), noting all 300 system-prompt repeats are preserved as valid, untruncated JSON.

2. **Finding 5 (inferred token estimator mechanism) — Fixed in `RESULT.md` (Section 3, Finding 5).**
   - Tightened the inferred mechanism to state explicitly that an OpenAI BPE tokenizer (`tiktoken` `o200k_base`/`cl100k_base`) gives `1,801` tokens for the prompt (not `2,176`) and is ruled out.
   - Removed the vague `"or message-text tokenizer"` alternative and noted that `chars / 4` fits both counts (`8702 / 4 = 2175.5 → 2176`, `10 / 4 = 2.5 → 2`) only under round-half-to-even (`ceil` would give `3` completion tokens and `floor` would give `2,175` prompt tokens).

3. **Table 2.1 `create_stream/cumulative` OpenLLMetry row (ambiguous `(#2)` reference) — Fixed in `RESULT.md` (Section 2.1).**
   - Replaced `OpenLLMetry stream +1 output (#2)` with `OpenLLMetry stream output_tokens 124 vs 123 (+1)` so it no longer points ambiguously to Finding #2.
   - Also replaced the similarly ambiguous `(#1)` markers on the adjacent `openllmetry` (default) rows in Table 2.1 with `(Finding #3)` so every cross-reference matches Section 3's numbering.

4. **Optional nit (Arrow Flight "98 columns" window dependence) — Applied in `RESULT.md` (Section 1 Readback APIs item 3; Section 3 Findings 5 & 6).**
   - Qualified all three mentions of `98` Arrow Flight columns as specific to the 28-span query window, noting that the column count depends on the span attributes present in the queried window.

5. **Secret / PII / local-path hygiene — Verified (0 hits; no raw-file scrubbing required).**
   - Confirmed `REVIEW.md` reported 0 secret/PII hits and re-scanned every file in `industry/arize-ax/` (including the edited `RESULT.md` and this `CHANGES.md`) against all values in `~/.tracecheck-secrets/arize-ax.env`, email addresses, local home directory paths, and the local username (0 hits).
