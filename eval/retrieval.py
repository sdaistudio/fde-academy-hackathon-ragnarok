"""Measures retrieval on its own. For each question in eval/retrieval.jsonl, is the deciding file and clause
in the top 1 / top 5 results of the clause index?  Also reports whether the whole pipeline cites it.
    python eval/retrieval.py                   current index
    INDEX_BASELINE=1 python eval/retrieval.py  the index before the change recorded in EVALUATION.md
    STEM=1 python eval/retrieval.py            with light stemming (measured, not kept)"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import desk, store
rows = [json.loads(l) for l in open(os.path.join(ROOT, "eval", "retrieval.jsonl"), encoding="utf-8")]


def hit(c, r):
    return r["file"].lower() in c[0].lower() and (not r["clause"] or c[1].lower().split()[-1] == r["clause"].lower().split()[-1] and r["clause"].lower() in c[1].lower() or c[1].lower() == r["clause"].lower())


agg, misses = {}, []
for r in rows:
    res = [c for _, c in store.search(r["question"], 5)]
    h1, h5 = bool(res) and hit(res[0], r), any(hit(c, r) for c in res)
    srcs = " | ".join(desk.ask(r["question"], {"id": "ST-031", "role": "claims_manager"})["sources"]).lower()
    hp = r["file"].lower() in srcs and (not r["clause"] or r["clause"].lower() in srcs)
    for k in (r["kind"], "ALL"):
        a = agg.setdefault(k, [0, 0, 0, 0]); a[0] += 1; a[1] += h1; a[2] += h5; a[3] += hp
    if not h5:
        misses.append(f"{r['id']} [{r['kind']}] {r['question']} -> wanted {r['file']} {r['clause']}; got {res[0][0] + ', ' + res[0][1] if res else 'nothing'}")
print(f"index: {len(store.CHUNKS)} chunks{' (baseline)' if os.environ.get('INDEX_BASELINE') else ''}{' +stem' if os.environ.get('STEM') else ''}")
print(f"{'kind':<12}{'n':>4}{'top 1':>8}{'top 5':>8}{'pipeline cites it':>20}")
for k in ["text PDF", "Word", "Markdown", "scan", "image", "audio", "spreadsheet", "ALL"]:
    if k in agg:
        n, a, b, c = agg[k]
        print(f"{k:<12}{n:>4}{a / n:>8.0%}{b / n:>8.0%}{c / n:>20.0%}")
print("\nnot in top 5:")
print("\n".join("  " + m for m in misses) or "  none")
