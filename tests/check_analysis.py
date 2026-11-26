import json, sys, time
sys.path.insert(0, "backend")
from pathlib import Path
import analysis
truth = json.loads(Path("tests/audio/truth.json").read_text())
for name, t in truth.items():
    t0 = time.time()
    a = analysis.analyze(f"tests/audio/{name}")
    P = a["period"]
    # phase error vs truth, modulo one beat, in ms
    err = ((a["first_beat"] - t["first_beat"] + P/2) % P - P/2) * 1000
    db_t = a["first_beat"] + a["downbeat_index"] * P
    bar = 4 * 60.0 / t["bpm"]
    dberr = ((db_t - t["first_beat"] + bar/2) % bar - bar/2) * 1000
    print(f"{name}: downbeat err {dberr:+.1f} ms |")
    print(f"{name}: bpm {a['bpm']:.3f} (truth {t['bpm']})  key {a['key']['name']} {a['key']['camelot']} (truth {t['key']}) "
          f"phase err {err:+.1f} ms  downbeat idx {a['downbeat_index']} scores {a['downbeat_scores']}  [{time.time()-t0:.1f}s]")
