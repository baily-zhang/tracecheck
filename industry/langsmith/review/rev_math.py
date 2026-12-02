"""Reviewer's independent truth/cost math for every row of RESULT.md section 2.

Truth tokens come from the mock files; prices from LangSmith's own BUILTIN map (rev_pricemap.json,
read by rev_driver.py). Stored costs are recomputed from the STORED token counts in RESULT.md with the
same prices, to check the table's internal consistency. Prints rows that disagree by > 1e-9.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
import mock_anthropic as MA  # noqa: E402
import mock_gemini as MG  # noqa: E402
import mock_openai as MO  # noqa: E402

M = 1e-6
SON = dict(inp=3 * M, cr=0.30 * M, w5=3.75 * M, w1=6 * M, out=15 * M)
GPT = dict(inp=1.25 * M, cr=0.125 * M, out=10 * M)
GEM = dict(inp=1.25 * M, cr=0.125 * M, out=10 * M)


def anth_truth(scen):
    u = MA.SCENARIOS[scen]
    cc = u.get("cache_creation", {"ephemeral_5m_input_tokens": u["cache_creation_input_tokens"],
                                  "ephemeral_1h_input_tokens": 0})
    return (u["input_tokens"] * SON["inp"] + u["cache_read_input_tokens"] * SON["cr"]
            + cc["ephemeral_5m_input_tokens"] * SON["w5"] + cc["ephemeral_1h_input_tokens"] * SON["w1"]
            + u["output_tokens"] * SON["out"])


def anth_stored(inp_total, cr, w5, w1, out):
    base = inp_total - cr - w5 - w1
    return base * SON["inp"] + cr * SON["cr"] + w5 * SON["w5"] + w1 * SON["w1"] + out * SON["out"]


def oai_truth(scen):
    u = MO.SCENARIOS[scen]
    return (u["prompt"] - u["cached"]) * GPT["inp"] + u["cached"] * GPT["cr"] + u["completion"] * GPT["out"]


def gem_truth(scen):
    u = MG.SCENARIOS[scen]
    return ((u["prompt"] - u["cached"]) * GEM["inp"] + u["cached"] * GEM["cr"]
            + (u["candidates"] + u["thoughts"]) * GEM["out"])


def oai_stored(inp, cr, out, p=GPT):
    return (inp - cr) * p["inp"] + cr * p["cr"] + out * p["out"]


# (label, stored tokens -> recomputed stored cost, RESULT stored cost, truth cost, RESULT truth, RESULT ratio)
T = anth_truth
rows = [
    ("A ollm cw (2 spans)", 2 * anth_stored(1937, 0, 1900, 0, 111), 0.017802, T("cache_write"), 0.008901, 2.0),
    ("A ollm cr (2 spans)", 2 * anth_stored(1954, 1900, 13, 0, 123), 0.0051735, T("cache_read"), 0.00258675, 2.0),
    ("A ollm stream (123+124)", anth_stored(1954, 1900, 13, 0, 123) + anth_stored(1954, 1900, 13, 0, 124),
     0.0051885, T("cache_read"), 0.00258675, 2.0058),
    ("A ollm think (2 spans)", 2 * anth_stored(29, 0, 0, 0, 800), 0.024174, T("thinking"), 0.012087, 2.0),
    ("A ollm cw1h (2 spans, 5m)", 2 * anth_stored(1937, 0, 1900, 0, 111), 0.017802, T("cache_write_1h"), 0.013176, 1.3511),
    ("A nootel cw", anth_stored(1937, 0, 1900, 0, 111), 0.008901, T("cache_write"), 0.008901, 1.0),
    ("A nootel cw1h", anth_stored(1937, 0, 1900, 0, 111), 0.008901, T("cache_write_1h"), 0.013176, 0.6755),
    ("A native cw1h", anth_stored(1937, 0, 1900, 0, 111), 0.008901, T("cache_write_1h"), 0.013176, 0.6755),
    ("A oinf cw (no details)", anth_stored(1937, 0, 0, 0, 111), 0.007476, T("cache_write"), 0.008901, 0.8399),
    ("A oinf cr (no details)", anth_stored(1954, 0, 0, 0, 123), 0.007707, T("cache_read"), 0.00258675, 2.9794),
    ("A oinf stream", anth_stored(1954, 0, 0, 0, 123), 0.007707, T("cache_read"), 0.00258675, 2.9794),
    ("A oinf think", anth_stored(29, 0, 0, 0, 800), 0.012087, T("thinking"), 0.012087, 1.0),
    ("A oinf cw1h", anth_stored(1937, 0, 0, 0, 111), 0.007476, T("cache_write_1h"), 0.013176, 0.5674),
    ("A wrap cw", anth_stored(1937, 0, 1900, 0, 111), 0.008901, T("cache_write"), 0.008901, 1.0),
    ("A wrap cr", anth_stored(1954, 1900, 13, 0, 123), 0.00258675, T("cache_read"), 0.00258675, 1.0),
    ("A wrap stream (pending)", 0.0, 0.0, T("cache_read"), 0.00258675, 0.0),
    ("A wrap msgs.stream cr", anth_stored(1954, 1900, 13, 0, 123), 0.00258675, T("cache_read"), 0.00258675, 1.0),
    ("A wrap msgs.stream cw1h", anth_stored(1937, 0, 0, 1900, 111), 0.013176, T("cache_write_1h"), 0.013176, 1.0),
    ("A wrap think", anth_stored(29, 0, 0, 0, 800), 0.012087, T("thinking"), 0.012087, 1.0),
    ("A wrap cw1h", anth_stored(1937, 0, 0, 1900, 111), 0.013176, T("cache_write_1h"), 0.013176, 1.0),
    ("A wrap mixed", anth_stored(1937, 0, 400, 1500, 111), 0.012276, T("cache_write_mixed"), 0.012276, 1.0),
    ("O ollm cached", oai_stored(2006, 1920, 300), 0.0033475, oai_truth("cached"), 0.0033475, 1.0),
    ("O ollm reasoning", oai_stored(120, 0, 900), 0.009150, oai_truth("reasoning"), 0.009150, 1.0),
    ("O oinf cached (no details)", oai_stored(2006, 0, 300), 0.0055075, oai_truth("cached"), 0.0033475, 1.6453),
    ("O oinf reasoning", oai_stored(120, 0, 900), 0.009150, oai_truth("reasoning"), 0.009150, 1.0),
    ("O wrap cached", oai_stored(2006, 1920, 300), 0.0033475, oai_truth("cached"), 0.0033475, 1.0),
    ("O wrap reasoning", oai_stored(120, 0, 900), 0.009150, oai_truth("reasoning"), 0.009150, 1.0),
    ("G oinf think", oai_stored(120, 0, 900, GEM), 0.009150, gem_truth("thinking"), 0.009150, 1.0),
    ("G oinf cached (no details)", oai_stored(2006, 0, 300, GEM), 0.0055075, gem_truth("cached"), 0.0033475, 1.6453),
    ("G ollm think", oai_stored(120, 0, 900, GEM), 0.009150, gem_truth("thinking"), 0.009150, 1.0),
    ("G wrap cached", oai_stored(2006, 1920, 300, GEM), 0.0033475, gem_truth("cached"), 0.0033475, 1.0),
    # wrap_gemini: completion=260, reasoning=640 (subset) -> base max(0, 260-640)=0, reasoning 640 at out rate
    ("G wrap think", 120 * GEM["inp"] + max(0, 260 - 640) * GEM["out"] + 640 * GEM["out"], 0.006550,
     gem_truth("thinking"), 0.009150, 0.7158),
]

bad = 0
for label, sc, rsc, tc, rtc, rr in rows:
    ratio = sc / tc if tc else 0
    ok = abs(sc - rsc) < 1e-9 and abs(tc - rtc) < 1e-9 and abs(round(ratio, 4) - rr) < 1e-9
    bad += not ok
    print(f"{'OK ' if ok else 'BAD'} {label:30s} stored={sc:.8f} (R {rsc:.8f}) truth={tc:.8f} (R {rtc:.8f}) "
          f"ratio={ratio:.4f} (R {rr}) delta={100 * (ratio - 1):+.2f}%")
print("mismatching rows:", bad)
