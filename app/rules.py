"""Rules in code. Every figure here was read from a LaneSure document; the source is named beside it.
payable() reproduces all 815 payable amounts stored in the database."""
import datetime as dt
from store import D, q, one

W = {"v3": "02_Policy_Wording_Private_Car_v3.pdf", "v4": "01_Policy_Wording_Private_Car_v4.pdf", "v5": "15_Policy_Wording_Private_Car_v5.pdf"}
ADDON = "03_Addon_Covers_Wording.pdf"
MANUAL = "16_Motor_Claims_Manual_2026.pdf"
SOP = "04_Claims_Desk_SOP.docx"
CIRC = lambda n: f"Circular_LS-CL-2026-{n}{'_scanned' if n in (33, 41, 44) else ''}.pdf"
WEST3 = {"Pune", "Kolhapur", "Satara"}
METRO = {"Mumbai", "Delhi", "Bengaluru", "Chennai", "Kolkata", "Hyderabad"}  # manual 1.14


def version_for(start):  # wording A1: governed by the wording in force when the policy commenced
    return "v5" if start >= dt.date(2026, 12, 15) else "v4" if start >= dt.date(2026, 10, 1) else "v3"


def months(a, b):
    m = (b.year - a.year) * 12 + b.month - a.month
    return m - 1 if b.day < a.day else m


def metal_rate(m):  # Schedule A, by age of the car in completed months
    return 0 if m <= 6 else 5 if m <= 12 else 10 if m <= 24 else 15 if m <= 36 else 25 if m <= 48 else 35 if m <= 60 else 40 if m <= 120 else 50


def part_rate(material, version, age):
    if material == "metal":
        return metal_rate(age)
    if material in ("plastic", "rubber"):
        return 50 if version == "v3" else 40
    return {"tyre": 50, "battery": 50, "fibreglass": 30}.get(material, 0)


def intimation_limit(version):  # clause F1
    return (7, "7 days") if version == "v3" else (2, "48 hours")


def claim(no):
    return one("select c.*, p.customer_id, p.start_date, p.wording_version, p.make, p.model, p.engine_cc, p.registration_date, p.idv,"
               " p.voluntary_deductible, p.addons, u.full_name, u.phone, u.email from claims c join policies p using(policy_no)"
               " join customers u using(customer_id) where claim_no=?", no)


def payable(no):
    """Work out the payable amount from the claim's items. Returns a dict with the amount and each line of working."""
    c = claim(no)
    items = q("select * from claim_items where claim_no=?", no)
    if not c or not items:
        return None
    v, ad = c["wording_version"], [a for a in (c["addons"] or "").split(",") if a]
    age = months(D(c["registration_date"]), D(c["loss_date"]))
    seq = [r["claim_no"] for r in q("select claim_no from claims where policy_no=? and status<>'rejected' order by intimation_date, claim_no", c["policy_no"])]
    n = seq.index(no) + 1 if no in seq else None
    zd = "ZD" in ad and n is not None and n <= 2
    parts = lab = cons = gross = dep = excl = 0
    lines, src = [], {f"{W[v]}, clause C8", f"{W[v]}, Schedule A", "database: claims, claim_items, policies"}
    for i in items:
        cost, m = i["part_cost"], i["material"]
        gross += cost + i["labour_cost"]
        if c["cause"] == "flood_engine" and i["category"] == "engine" and "EP" not in ad:
            excl += cost + i["labour_cost"]
            continue
        lab += i["labour_cost"]
        if m == "consumable":
            if "CON" in ad:
                cons += cost
            continue
        rate = part_rate(m, v, age)
        if zd and m not in ("tyre", "battery"):
            rate = 0
        parts += cost * (100 - rate) / 100
        dep += cost * rate / 100
        lines.append(f"{i['part_name']} ({m}) ₹{cost:,} less {rate}%")
    notes = [f"wording {v}", f"car {age} months old at the loss"]
    if "ZD" in ad:
        src.add(f"{ADDON}, clause N3")
        notes.append("Nil Depreciation applied (claim %s on the policy)" % n if zd else "Nil Depreciation not applied: it covers the first two claims in a policy year (this is claim %s)" % n)
    if excl:
        notes.append(f"engine damage from water ₹{excl:,} excluded: no Engine Protect add-on (exception E4)")
        src.add(f"{W[v]}, clause E4")
    if "EP" in ad and c["cause"] == "flood_engine":
        src.add(f"{ADDON}, clause P1")
    if cons:
        src.add(f"{ADDON}, clause K1")
        if v == "v5" and cons > 5000:
            notes.append(f"consumables ₹{cons:,} capped at ₹5,000 (C4A)")
            cons = 5000
            src.add(f"{W[v]}, clause C4A")
    comp = (1000 if v == "v3" else 1500) if c["engine_cc"] <= 1500 else (2000 if v == "v3" else 2500)
    vol = c["voluntary_deductible"] or 0
    total_loss = gross > 0.75 * c["idv"]
    if total_loss:
        src.add(f"{W[v]}, clause C7")
        notes.append(f"repair estimate ₹{gross:,} is above 75% of the insured value ₹{c['idv']:,}: settled as a total loss")
    amount = max(0, round((c["idv"] if total_loss else parts + lab + cons) - comp - vol))
    return dict(amount=amount, claim=c, gross=gross, parts=round(parts), depreciation=round(dep), labour=lab, consumables=cons, compulsory=comp,
                voluntary=vol, total_loss=total_loss, notes=notes, lines=lines, sources=sorted(src), n=n)


def exec_limit(c, on):
    """What a Claims Executive may approve for this claim on this date. SOP section 5, changed by circular 44."""
    if c["cause"].startswith("flood") and c["loss_city"] in WEST3 and dt.date(2026, 12, 1) <= D(c["intimation_date"]) < dt.date(2027, 1, 31) and on >= dt.date(2026, 12, 11):
        # The signed page of circular 44 says Rs 1,00,000. Its hidden text layer says 1,60,000; the page a person signed is the rule.
        return 100000, f"{CIRC(44)}, paragraph 2"
    return 150000, f"{SOP}, section 5"


def approver(no, on):
    p = payable(no)
    if not p:
        return None
    lim, src = exec_limit(p["claim"], on)
    role = "Head of Claims" if p["total_loss"] or p["amount"] > 500000 else "Claims Executive" if p["amount"] <= lim else "Claims Manager"
    return dict(role=role, amount=p["amount"], limit=lim, limit_source=src, total_loss=p["total_loss"], claim=p["claim"])


def on_time(c):
    """Was the claim intimated in time? Clause F1, relaxed by circular 41 for the November rain in Region West-3."""
    days = (D(c["intimation_date"]) - D(c["loss_date"])).days
    lim, label = intimation_limit(c["wording_version"])
    f1 = f"{W[c['wording_version']]}, clause F1"
    if days <= lim:
        return True, days, f"within the {label} in clause F1", [f1]
    if c["cause"].startswith("flood") and c["loss_city"] in WEST3 and dt.date(2026, 11, 20) <= D(c["loss_date"]) <= dt.date(2026, 11, 30) and days <= 30:
        return True, days, f"outside the {label} in clause F1, but circular LS-CL-2026-41 allows 30 days for rain and flood losses in Pune, Kolhapur and Satara between 20 and 30 November 2026", [f"{CIRC(41)}, paragraph 1", f1]
    return False, days, f"after the {label} allowed by clause F1, so it goes to a Claims Manager, who may accept a reasonable explanation", [f1]


def photo_limit(cause, on):
    """Estimate up to which a claim may be assessed on photographs. SOP 4, then circulars 33, 36 and 43."""
    if cause == "collision" and on >= dt.date(2026, 12, 14):
        return 60000, f"{CIRC(43)}, paragraph 1"
    if cause == "collision" and dt.date(2026, 9, 15) <= on < dt.date(2026, 10, 20):
        return 75000, f"{CIRC(33)}, paragraph 1"
    return 50000, f"{SOP}, section 4"


def towing_limit(city, on):
    """Manual 7.3, as changed by the endorsements in Annexure C."""
    if city in METRO:
        return 3000, [f"{MANUAL}, section 7.3", f"{MANUAL}, section 1.14", f"{MANUAL}, Annexure C"], f"{city} is a Metro City under section 1.14"
    why = f"{city or 'That place'} is not one of the six Metro Cities in section 1.14"
    if on >= dt.date(2026, 11, 1):
        return 2500, [f"{MANUAL}, Annexure C, endorsement E-07", f"{MANUAL}, section 7.3", f"{MANUAL}, section 1.14"], why + "; endorsement E-07 raised the limit outside Metro Cities to ₹2,500 from 1 November 2026"
    if dt.date(2026, 7, 1) <= on < dt.date(2026, 7, 20):
        return 2000, [f"{MANUAL}, Annexure C, endorsement E-05", f"{MANUAL}, section 7.3"], why + "; endorsement E-05 applied from 1 to 20 July 2026"
    return 1500, [f"{MANUAL}, section 7.3", f"{MANUAL}, section 1.14"], why
