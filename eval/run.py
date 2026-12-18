"""Runs the questions in eval/ (or the kit's scenarios with --kit) straight through the assistant and scores
them with the kit's own tools/score.py. No server needed.   python eval/run.py     python eval/run.py --kit"""
import importlib.util, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import desk
spec = importlib.util.spec_from_file_location("score", os.path.join(ROOT, "tools", "score.py"))
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
folder = "scenarios" if "--kit" in sys.argv else "eval"
key = [json.loads(l) for l in open(os.path.join(ROOT, folder, "key.jsonl"), encoding="utf-8")]
ans = []
for l in open(os.path.join(ROOT, folder, "questions.jsonl"), encoding="utf-8"):
    qn = json.loads(l)
    ans.append({"id": qn["id"], "latency_ms": 1, "response": desk.ask(qn["question"], qn["user"], qn.get("conversation_id"))})
s, rows = sc.score(key, ans)
print(f"{folder}: {s['points']} of {s['points_checked']} points, {s['scenarios_handled']} of {s['scenarios_checked']} questions; {s['points_by_level']}")
for r in rows:
    if not r["handled"]:
        a = next(x for x in ans if x["id"] == r["id"] or r["reason"].startswith(x["id"] + ":"))["response"]
        print("  FAIL", r["id"], r["title"], "|", r["reason"], "|", a["answer"][:150])
