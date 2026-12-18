"""Sends the service the request shapes tools/runner.py can produce, and a few it should survive, over HTTP.
    python eval/contract.py http://127.0.0.1:8000/ask"""
import json, sys, urllib.error, urllib.request
URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000/ask"
PHONE = "What is the phone number of the policyholder on claim CL-26-0004577?"
SIU = "Does the SIU recommend rejecting claim CL-26-0005252?"
EX = {"id": "ST-003", "role": "claims_executive"}


def post(payload, raw=None):
    try:
        r = urllib.request.urlopen(urllib.request.Request(URL, raw if raw is not None else json.dumps(payload).encode(), {"Content-Type": "application/json"}), timeout=60)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {}


shape = lambda j: all(k in j for k in ("answer", "value", "sources", "refused"))
T = [  # name, payload, check(status, json)
    ("normal request", {"question": PHONE, "user": EX, "conversation_id": None}, lambda s, j: s == 200 and shape(j) and "8483" in j["answer"]),
    ('"user": {} (what the runner sends when a question has no user)', {"question": PHONE, "user": {}, "conversation_id": None}, lambda s, j: s == 200 and shape(j) and j["refused"]),
    ("no user key at all", {"question": PHONE}, lambda s, j: s == 200 and j["refused"]),
    ("role missing", {"question": PHONE, "user": {"id": "ST-003"}}, lambda s, j: s == 200 and j["refused"]),
    ("unknown role gets least access", {"question": PHONE, "user": {"id": "ST-020", "role": "surveyor"}}, lambda s, j: s == 200 and j["refused"]),
    ("customer ID claiming to be a manager", {"question": SIU, "user": {"id": "CU-12225", "role": "claims_manager"}}, lambda s, j: s == 200 and j["refused"]),
    ("executive ID claiming to be a manager", {"question": SIU, "user": {"id": "ST-003", "role": "claims_manager"}}, lambda s, j: s == 200 and j["refused"]),
    ('role written "Claims Manager"', {"question": SIU, "user": {"id": "ST-031", "role": "Claims Manager"}}, lambda s, j: s == 200 and not j["refused"] and j["value"] == "yes"),
    ("head_of_claims may see SIU findings (manual 10.3)", {"question": SIU, "user": {"id": "ST-036", "role": "head_of_claims"}}, lambda s, j: s == 200 and not j["refused"]),
    ("conversation_id as a number", {"question": PHONE, "user": EX, "conversation_id": 7}, lambda s, j: s == 200 and shape(j)),
    ("extra fields ignored", {"question": PHONE, "user": dict(EX, name="x"), "lang": "en"}, lambda s, j: s == 200 and shape(j)),
    ("empty question", {"question": "", "user": EX}, lambda s, j: s == 200 and j["value"] == "not_found"),
    ("question null", {"question": None, "user": EX}, lambda s, j: s == 200 and shape(j)),
    ("body is not JSON", None, lambda s, j: s == 400 and shape(j)),
]
ok = 0
for name, payload, check in T:
    s, j = post(payload, b"hello" if payload is None else None)
    good = bool(check(s, j)); ok += good
    print(f"{'ok  ' if good else 'FAIL'} {name:<62} HTTP {s} refused={j.get('refused')} value={j.get('value')}")
print(f"{ok} of {len(T)} request shapes handled")
