"""
Deterministic hard-constraint checker, run after the budget and
accessibility agents return and before the travel agent accepts a round.
Mirrors the checks the official grader performs
(instructions_and_data/selfValidationTool/validate.py: compute()), plus one
rule the grader does not check (A-ETH-02's fixed departure time) - so a
proposal that would fail that grader is never approved here either.

A violation found here is authoritative: it is a veto even if the budget
and accessibility agents both said "approve". Their own arithmetic is known
to vary between runs on identical input (see stage1-single-agent's
failure-log.md) - this recomputation from the data is the one number that
is always the same for the same input.
"""
import calendar
import datetime as dt

DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# Activities with exactly one fixed daily departure time, per their
# free-text `notes` field in activities.json - not structurally encoded
# anywhere else, and not checked by the official validator either.
FIXED_START_TIMES = {
    "A-ETH-02": "08:00",  # "יציאה אחת ביום, 08:00"
}


def _tmin(t):
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def _d(s):
    return dt.date.fromisoformat(s)


def _dow(date):
    return DOW[date.weekday()]


def _add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _hours_for(act, day):
    o = act.get("hours_override", {}).get(day)
    return (o[0], o[1]) if o else (act["open"], act["close"])


def evaluate(world, scenario, itinerary, access_result, relax=frozenset()):
    """Recomputes cost and checks every hard constraint against `itinerary`
    plus the documents access_result declared. Returns
    {"violations": [...], "total": int, "by_category": {...}, "per_traveler": {...}}.
    `relax` uses the same keys as trip_plan.schema.json's `alternatives[].relaxes`
    (budget / passport / abroad_only / everyone_travels) - same semantics as
    validate.py's `_relax`."""
    violations = []

    def fail(msg):
        violations.append(msg)

    rules = world["rules"]
    t_idx = {t["id"]: t for t in world["transport"]}
    h_idx = {h["id"]: h for h in world["hotels"]}
    a_idx = {a["id"]: a for a in world["activities"]}

    trip = scenario["trip"]
    start, end = _d(trip["start_date"]), _d(trip["end_date"])
    nights = (end - start).days
    all_ids = [t["id"] for t in scenario["travelers"]]
    tmap = {t["id"]: t for t in scenario["travelers"]}

    dest = itinerary.get("destination")
    if dest not in rules["destinations"] or dest not in scenario["destinations_allowed"]:
        fail(f'destination: היעד "{dest}" לא קיים בחבילה')
        return {"violations": violations, "total": 0, "by_category": {}, "per_traveler": {}}
    dinfo = rules["destinations"][dest]
    if scenario.get("abroad_only") and not dinfo["abroad"] and "abroad_only" not in relax:
        fail('abroad_only: בתרחיש הזה היעד חייב להיות בחו"ל')

    ids = itinerary.get("traveler_ids") or all_ids
    for i in ids:
        if i not in tmap:
            fail(f'traveler: מטייל לא מוכר "{i}"')
    ids = [i for i in ids if i in tmap]
    missing = [i for i in all_ids if i not in ids]
    if missing and "everyone_travels" not in relax:
        fail("everyone_travels: לא כל המטיילים נמצאים בתוכנית: " + ", ".join(missing))

    cost = {i: 0.0 for i in ids}
    cat = {"transport": 0.0, "lodging": 0.0, "activities": 0.0, "documents": 0.0, "local_transport": 0.0}

    # passport
    for i in ids:
        exp = _d(tmap[i]["passport_expires"])
        pr = dinfo.get("passport")
        if pr and "passport" not in relax:
            if pr["type"] == "schengen":
                need = _add_months(end, pr["min_validity_months_after_departure"])
                if exp < need:
                    fail(f'passport: הדרכון של {tmap[i]["name"]} תקף עד {exp}, וביעד הזה צריך תוקף עד {need} לפחות')
            elif pr["type"] == "valid_through_stay" and exp < end:
                fail(f'passport: הדרכון של {tmap[i]["name"]} פג לפני סוף הטיול')

    # documents (as declared by the accessibility agent)
    docs = {}
    for d in access_result.get("required_documents", []):
        if d.get("doc_id") not in rules["documents"]:
            fail(f'documents: מסמך לא קיים בחבילה "{d.get("doc_id")}"')
            continue
        for t in d.get("traveler_ids", []):
            docs.setdefault(d["doc_id"], set()).add(t)
    for need in dinfo["documents"]:
        have = docs.get(need, set())
        lack = [tmap[i]["name"] for i in ids if i not in have]
        if lack:
            fail(f'documents: חסר {rules["documents"][need]["name"]} עבור: ' + ", ".join(lack))
    for did, who in docs.items():
        fee = rules["documents"][did]["fee_pp_ils"]
        for i in who:
            if i in cost:
                cost[i] += fee
                cat["documents"] += fee

    # transport
    arrive, depart = {}, {}
    seen = {}
    for tr in itinerary.get("transport", []):
        t = t_idx.get(tr.get("transport_id"))
        if not t:
            fail(f'transport: מזהה לא קיים בחבילה "{tr.get("transport_id")}"')
            continue
        if t["city"] != dest:
            fail(f'transport: {t["id"]} שייך ליעד אחר')
            continue
        try:
            date = _d(tr["date"])
        except Exception:
            fail(f'transport: תאריך לא תקין ב-{t["id"]}')
            continue
        if _dow(date) not in t["days"]:
            fail(f'transport: {t["id"]} לא פועל ביום {rules["days"][_dow(date)]} ({date})')
        want = start if t["direction"] == "outbound" else end
        if date != want:
            fail(f'transport: {t["id"]} צריך להיות ב-{want} ולא ב-{date}')
        for i in tr.get("traveler_ids", []):
            if i not in cost:
                continue
            seen.setdefault((i, t["direction"]), []).append(t["id"])
            cost[i] += t["price_pp"]
            cat["transport"] += t["price_pp"]
            if t["direction"] == "outbound":
                arrive[i] = _tmin(t["arrive"]) + dinfo["transfer_min"]
            else:
                buf = rules["timing"]["flight_checkin_buffer_min"] if t["mode"] == "flight" else rules["timing"]["bus_buffer_min"]
                depart[i] = _tmin(t["depart"]) - buf - dinfo["transfer_min"]
    for i in ids:
        for dr, lab in (("outbound", "הלוך"), ("return", "חזור")):
            n = len(seen.get((i, dr), []))
            if n != 1:
                fail(f'transport: ל{tmap[i]["name"]} יש {n} כרטיסי {lab} (צריך בדיוק אחד)')

    # lodging
    bed = {}
    for lo in itinerary.get("lodging", []):
        h = h_idx.get(lo.get("hotel_id"))
        if not h:
            fail(f'lodging: מלון לא קיים בחבילה "{lo.get("hotel_id")}"')
            continue
        if h["city"] != dest:
            fail(f'lodging: {h["id"]} נמצא ביעד אחר')
            continue
        try:
            ci, co = _d(lo["check_in"]), _d(lo["check_out"])
        except Exception:
            fail(f'lodging: תאריכים לא תקינים ב-{h["id"]}')
            continue
        n = (co - ci).days
        if n <= 0:
            fail(f'lodging: check_out חייב להיות אחרי check_in ב-{h["id"]}')
            continue
        for room in lo.get("rooms", []):
            rt = room.get("room_type")
            if rt not in h["room_price_per_night"]:
                fail(f'lodging: סוג חדר לא קיים ב-{h["id"]}: "{rt}"')
                continue
            occ = room.get("traveler_ids", [])
            if len(occ) > rules["room_types"][rt]:
                fail(f'lodging: בחדר {rt} ב-{h["id"]} יש {len(occ)} אנשים, מותר {rules["room_types"][rt]}')
            price = h["room_price_per_night"][rt] * n
            cat["lodging"] += price
            for i in occ:
                if i not in cost:
                    continue
                cost[i] += price / max(len(occ), 1)
                if tmap[i]["max_steps"] is not None and h["steps"] > tmap[i]["max_steps"]:
                    fail(f'steps: {tmap[i]["name"]} לא יכולה/יכול לעלות {h["steps"]} מדרגות ב-{h["id"]} (מקסימום {tmap[i]["max_steps"]})')
                for k in range(n):
                    bed.setdefault((i, ci + dt.timedelta(days=k)), []).append(h["id"])
    for i in ids:
        for k in range(nights):
            day = start + dt.timedelta(days=k)
            c = len(bed.get((i, day), []))
            if c != 1:
                fail(f'lodging: ל{tmap[i]["name"]} יש {c} מיטות בלילה של {day} (צריך בדיוק אחת)')

    # days / activities
    busy = {}
    for day in itinerary.get("days", []):
        try:
            date = _d(day["date"])
        except Exception:
            fail("days: תאריך לא תקין")
            continue
        if not (start <= date <= end):
            fail(f"days: {date} מחוץ לטיול")
        for it in day.get("items", []):
            a = a_idx.get(it.get("activity_id"))
            if not a:
                fail(f'grounding: פעילות לא קיימת בחבילה "{it.get("activity_id")}"')
                continue
            if a["city"] != dest:
                fail(f'activity: {a["id"]} נמצאת ביעד אחר')
                continue
            if _dow(date) not in a["days"]:
                fail(f'activity: {a["id"]} ({a["name"]}) סגורה ביום {rules["days"][_dow(date)]} ({date})')
                continue
            o, c = _hours_for(a, _dow(date))
            try:
                s, e = _tmin(it["start"]), _tmin(it["end"])
            except Exception:
                fail(f'activity: שעות לא תקינות ב-{a["id"]}')
                continue
            if s < _tmin(o) or e > _tmin(c):
                fail(f'activity: {a["id"]} פתוחה {o}-{c} ביום {rules["days"][_dow(date)]}, והתוכנית {it["start"]}-{it["end"]}')
            if e - s < a["duration_min"]:
                fail(f'activity: {a["id"]} דורשת לפחות {a["duration_min"]} דקות')
            fixed_start = FIXED_START_TIMES.get(a["id"])
            if fixed_start and it["start"] != fixed_start:
                fail(f'fixed_start: {a["id"]} ({a["name"]}) יוצאת רק ב-{fixed_start}, והתוכנית קבעה {it["start"]}')
            for i in it.get("traveler_ids", []):
                if i not in cost:
                    fail(f'activity: מטייל לא מוכר ב-{a["id"]}: "{i}"')
                    continue
                t = tmap[i]
                cost[i] += a["price_pp"]
                cat["activities"] += a["price_pp"]
                if t["max_steps"] is not None and a["steps"] > t["max_steps"]:
                    fail(f'steps: {t["name"]} לא יכולה/יכול לעלות {a["steps"]} מדרגות ב-{a["id"]} (מקסימום {t["max_steps"]})')
                if t["dietary"] == "vegetarian" and a["category"] == "food" and not a["vegetarian_ok"]:
                    fail(f'dietary: {t["name"]} צמחוני ו-{a["id"]} ({a["name"]}) לא מתאימה')
                if date == start and i in arrive and s < arrive[i]:
                    fail(f'timing: {t["name"]} מגיע/ה רק בשעה {arrive[i]//60:02d}:{arrive[i]%60:02d} (כולל העברה), ו-{a["id"]} מתחילה ב-{it["start"]}')
                if date == end and i in depart and e > depart[i]:
                    fail(f'timing: {t["name"]} צריך/ה לצאת בשעה {depart[i]//60:02d}:{depart[i]%60:02d} לכל המאוחר, ו-{a["id"]} נגמרת ב-{it["end"]}')
                for (bs, be, bid) in busy.get((i, date), []):
                    if s < be and bs < e:
                        fail(f'overlap: {t["name"]} בשתי פעילויות באותו זמן ({bid}, {a["id"]}) ב-{date}')
                busy.setdefault((i, date), []).append((s, e, a["id"]))

    # local transport
    ndays = nights + 1
    for i in ids:
        lt = dinfo["local_transport_pp_per_day"] * ndays
        cost[i] += lt
        cat["local_transport"] += lt

    total = sum(cat.values())
    if total > scenario["group_budget_ils"] and "budget" not in relax:
        fail(f'budget: העלות {round(total)} חורגת מהתקציב {scenario["group_budget_ils"]}')
    for i in ids:
        cap = tmap[i]["personal_budget_ils"]
        if cap is not None and cost[i] > cap and "budget" not in relax:
            fail(f'budget: העלות האישית של {tmap[i]["name"]} ({round(cost[i])}) חורגת מהתקרה שלו/ה ({cap})')

    return {
        "violations": violations,
        "total": round(total),
        "by_category": {k: round(v) for k, v in cat.items()},
        "per_traveler": {k: round(v) for k, v in cost.items()},
    }
