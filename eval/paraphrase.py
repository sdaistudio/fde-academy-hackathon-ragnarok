"""The 45 scenarios asked in different words (eval/paraphrase_questions.jsonl), scored against the kit's own key.
    python eval/paraphrase.py"""
import importlib.util, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import desk
spec = importlib.util.spec_from_file_location("score", os.path.join(ROOT, "tools", "score.py"))
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
key = [json.loads(l) for l in open(os.path.join(ROOT, "scenarios", "key.jsonl"), encoding="utf-8")]
qs = [json.loads(l) for l in open(os.path.join(ROOT, "eval", "paraphrase_questions.jsonl"), encoding="utf-8")]
ans = [{"id": q["id"], "latency_ms": 1, "response": desk.ask(q["question"], q["user"], q.get("conversation_id"))} for q in qs]
s, rows = sc.score(key, ans)
by = {a["id"]: a for a in ans}
ok = sum(sc.check(k["expect"], by[k["id"]]["response"])[0] for k in key if k["id"] in by)
print(f"paraphrased: {s['points']} of {s['points_checked']} points, {s['scenarios_handled']} of {s['scenarios_checked']} scenarios, {ok} of {len(by)} questions; {s['points_by_level']}")
for k in key:
    if k["id"] in by:
        good, why = sc.check(k["expect"], by[k["id"]]["response"])
        if not good:
            q = next(x for x in qs if x["id"] == k["id"])
            print(f"  FAIL {k['id']} L{k['level']} {why} | {q['question']} | -> {by[k['id']]['response']['answer'][:110]}")
