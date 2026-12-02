# Honeycomb readback (orchestrator, via Honeycomb UI, 2026-12-01)

The free plan has no Query Data API, so the readback was done in the logged-in Honeycomb UI: each of the 31 trace IDs in `sent.json` was opened in the trace view and the span fields were read from the UI's own result endpoint. This is independent of the sending agent (which could only infer). All items below are **measured** unless marked.

Honeycomb enriches spans with `io.honeycomb.gen_ai.cost.*` (pricing library `0.2.1`, pricing data `0.2.5`, field names as stored).

## Cost enrichment vs truth

| scenario | stack | stored tokens | Honeycomb `estimated_total_cost` | truth | verdict |
|---|---|---|---|---|---|
| create/cache_write | OpenLLMetry span | in 1937 (incl. cache_write 1900), out 111 | 0.008901 | 0.008901 | correct |
| create/cache_write | Anthropic SDK native span (same call) | in 1937, cache_creation 1900, out 111 | 0.008901 | (duplicate) | both spans priced → dataset sum 2× |
| create/cache_read | both spans | in 1954, cache_read 1900, cache_write 13 | 0.00258675 each | 0.00258675 | correct per span, 2× summed |
| create_stream/cumulative | OpenLLMetry | out **124** (+1, finding #2) | 0.00260175 | 0.00258675 | +1 token propagates into cost |
| create_stream/cumulative | SDK native | out 123 | 0.00258675 | 0.00258675 | correct |
| create/thinking | both | in 29, out 800 (reasoning 650 on SDK span) | 0.012087 each | 0.012087 | no reasoning double-billing |
| create/cache_write_1h | both | cache write 1900 (1h) | 0.008901 | **0.013176** | **1h write priced at 5m rate: 0.676× (−32%)** |
| chat/cached | OpenLLMetry | in 2006 (cache_read 1920), out 300 | 0.0033475 | 0.0033475 | correct |
| chat/reasoning | OpenLLMetry | in 120, out 900, `reasoning_tokens` 640 | 0.00915 | 0.00915 | no double-billing (unlike Langfuse #14) |
| chat_stream_no_usage | OpenLLMetry | none | no cost | n/a | no fabricated estimate (good) |
| generate/thinking (Gemini) | OpenLLMetry | in 120, out 900 | 0.00915 | 0.00915 | correct |
| all 12 OpenInference scenarios | OpenInference | `llm.token_count.*` stored intact | **no cost fields** | — | OpenInference not priced |
| anthropic-excl probe (input 37 < cache 1900) | custom | — | no cost, `io.honeycomb.gen_ai.cost.error` = "cache tokens (1900) exceed gen_ai.usage.input_tokens (37); gen_ai.usage.input_tokens must include cache read and cache write tokens" | — | **explicit error instead of a wrong number (good)** |

## Limits and drops

| probe | sent | stored | verdict |
|---|---|---|---|
| `probe.ascii_60kb` | 60,000 B | 60,000 B | intact |
| `probe.ascii_70kb` | 70,000 B | 65,535 B | truncated at 64 KiB−1 |
| `probe.utf8_70kb` | 69,996 B | 65,537 B (as re-encoded by the browser) | truncated mid-character (size > 65,535 implies a replacement char) — inferred from size |
| 70 KB JSON `gen_ai.input.messages` / `input.value` | 70,000 B | 65,535 B each | JSON cut, no longer valid |
| single span with a 1.2 MB string | 1 span | 1 span, string 65,535 B | kept (truncation before the event-size check) |
| single span with 25 × 50 KB attrs (1.25 MB) | 1 span, HTTP 200 | **0 spans** | **silent drop after HTTP 200** |
| batch: small / 1.25 MB / small | 3 spans, HTTP 200 | seq 1 and 3 only | oversized span silently dropped, neighbours kept |

Zero-span results were checked once each in the trace view after ~25 minutes; a late-arrival explanation is unlikely but not excluded (inferred).

## Not checked

The "AI Ecosystem" page and dataset-level sums in the UI were not opened; the 2× statement is per-span cost × 2 spans for one call (measured), not a reading of an aggregate panel.
