# python sweep.py "label K=V K=V" "label2 K=V" ...
import sys, subprocess, os
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("SRC", r"C:\Users\Oleg\Desktop\radar\radar")
for spec in sys.argv[1:]:
    a = spec.split()
    r = subprocess.run([sys.executable, os.path.join(HERE, "run.py"), SRC] + a, capture_output=True, text=True, encoding="utf-8", errors="replace")
    keep = [l for l in r.stdout.splitlines() if l.startswith("==") or any(k in l for k in os.environ.get("SHOW", "jet_city,  all,  jet ").split(","))]
    print("\n".join(keep) or r.stderr[-1500:], flush=True)
