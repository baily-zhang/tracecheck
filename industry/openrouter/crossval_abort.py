"""Cross-validation retry of F4 (client-aborted stream). One request on a verified $0 ':free' model.
The first try in crossval_rerun.py never aborted (reasoning ate the output, stream completed), so this mirrors
RESULT's ernie_stream_abort payload (reasoning disabled, 40-city list) and closes after 5 content chunks.
Reuses crossval_rerun helpers; key in memory only. Output: crossval_abort_raw.json
"""
import json, os, sys, time
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crossval_rerun as cv

models = cv.get("/models", auth=False)[1]["data"]
cv.free_guard(models, cv.ERN)
prompt = "Write a numbered list of 40 distinct European cities with one-sentence historical facts for each."
s, t = cv.post_stream({"model": cv.ERN, "stream": True, "temperature": 0, "max_tokens": 800, "user": cv.RUN + "-abort2",
                       "reasoning": {"enabled": False}, "messages": [{"role": "user", "content": prompt}]}, abort_after=5)
out = {**s, "prompt_chars": len(prompt), "generation": cv.poll_gen(s["id"], t)}
time.sleep(30)
out["generation_reread_30s"] = cv.poll_gen(s["id"], time.time(), limit=10)
out["key_after"] = cv.scrub(cv.get("/key")[1].get("data", {})).get("free_model_daily_requests")
json.dump(out, open(os.path.join(cv.DIR, "crossval_abort_raw.json"), "w"), indent=2)
print(json.dumps(out, indent=1))
