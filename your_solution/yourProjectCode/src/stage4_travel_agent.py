"""
Stage 4: the Travel Agent (orchestrator).

Implemented as deterministic Python control flow, NOT as its own LLM call -
per roles.md, the Travel Agent "doesn't choose anything itself, it only
orchestrates" (sequencing, the veto/revise loop, the feasible/infeasible
decision, and assembling the final trip_plan + trace). Since its job is
bookkeeping and routing, not creative content generation, there is nothing
for an LLM call to add here - it would just be extra cost and an extra
place to drift from the documented rules in stage4-travel-agent/rules.md.

The 3 specialist agents it calls (Itinerary, Budget, Accessibility &
Constraints) are the real `claude` CLI calls, via agents.py. Two more
deterministic Python modules sit around them: `floor.py` (computed before
the first proposal - which destinations are even possible, and their price
floor) and `checks.py` (computed after the budget/accessibility agents, on
every round - an independent recomputation that can veto even an approved
round, because the agents' own arithmetic is known to vary between runs on
identical input; see stage1-single-agent/failure-log.md).
"""
import datetime as dt
import json
import os

import checks
import floor
from agents import call_itinerary, call_budget, call_accessibility, extract_relevant
from world import load_world, load_scenario, OUTPUTS_DIR, REPO_ROOT

MAX_ROUNDS = 3
RELAX_KEYS = {"budget", "passport", "abroad_only", "everyone_travels"}
REQUIRED_ITINERARY_FIELDS = ("destination", "traveler_ids", "transport", "lodging", "days")
ESCALATIONS_DIR = os.path.join(REPO_ROOT, "your_solution", "yourProjectCode", "escalations")


class NeedsEscalation(Exception):
    """Raised when 3 rounds are exhausted while floor.py has NOT ruled out
    at least one destination - since floor.py only models money and two
    kinds of hard caps, this is genuinely ambiguous: it could be the agents
    getting tangled up (a prompt/agent issue), or it could be a real
    constraint floor.py simply doesn't check yet (as happened with personal
    budget caps before that was fixed) - either way, main() must not write
    a trip_plan claiming impossibility, since floor.py never proved that.
    See rules.md. Carries the trace built so far (already including the
    escalate event) and a question_for_human, so write_escalation()/main()
    can still persist both a trace file and a real question even though no
    trip_plan is written."""
    def __init__(self, scenario_id, possible_destinations, history, question, trace):
        self.scenario_id = scenario_id
        self.possible_destinations = possible_destinations
        self.history = history
        self.question = question
        self.trace = trace
        super().__init__(
            f"[{scenario_id}] 3 rounds exhausted but floor.py did not rule out "
            f"{possible_destinations} - unresolved disagreement, not a proven infeasibility"
        )


def destination_ok(itinerary, possible_destinations):
    dest = itinerary.get("destination")
    if dest not in possible_destinations:
        return False, (f'היעד "{dest}" לא ברשימת היעדים שעברו את הבדיקה המקדימה '
                        f'(דרכון/abroad_only/רצפת מחיר): {sorted(possible_destinations)}')
    missing_fields = [f for f in REQUIRED_ITINERARY_FIELDS if f not in itinerary]
    if missing_fields:
        return False, f'ההצעה חסרה שדות חובה: {", ".join(missing_fields)}'
    return True, None


def proposal_grounded(world, itinerary):
    """Quick pre-check before spending a budget/accessibility agent call:
    does every id the proposal references actually exist in the data
    package? checks.py would catch this too (it resolves ids independently
    from the full world, not from extract_relevant's narrowed slice), but
    failing fast here avoids two wasted LLM calls on an obviously
    hallucinated proposal."""
    _, missing_ids = extract_relevant(world, itinerary)
    if missing_ids:
        return False, f'ההצעה מתייחסת למזהים שלא קיימים בחבילת הנתונים: {", ".join(missing_ids)}'
    return True, None


def traveler_name(scenario, traveler_id):
    for t in scenario["travelers"]:
        if t["id"] == traveler_id:
            return t["name"]
    return traveler_id


# Wishes that are structurally in tension with each other regardless of the
# specific itinerary - a quiet-seeker and a nightlife-seeker in the same
# group always need *some* resolution (separate lodging, separate evening
# activities), so this must show up in tradeoffs even when both wishes end
# up satisfied, not only when one is dropped.
OPPOSING_WISHES = (("שקט", "חיי לילה"),)


def _traveler_hotels(world, itinerary, traveler_id):
    h_idx = {h["id"]: h for h in world["hotels"]}
    hotels = []
    for lo in itinerary.get("lodging", []):
        h = h_idx.get(lo.get("hotel_id"))
        if not h:
            continue
        for room in lo.get("rooms", []):
            if traveler_id in room.get("traveler_ids", []):
                hotels.append(h)
    return hotels


def _traveler_activity_categories(world, itinerary, traveler_id):
    a_idx = {a["id"]: a for a in world["activities"]}
    cats = set()
    for day in itinerary.get("days", []):
        for item in day.get("items", []):
            if traveler_id in item.get("traveler_ids", []):
                a = a_idx.get(item.get("activity_id"))
                if a:
                    cats.add(a["category"])
    return cats


def wish_conflict_tradeoffs(world, scenario, itinerary):
    """Every traveler pair with structurally opposing wishes (e.g. quiet vs
    nightlife), with how the FINAL itinerary actually resolved it - checked
    against the real lodging (is the quiet-wanter's hotel quiet=true?) and
    the real days (does the quiet-wanter appear in a nightlife activity?),
    not just reported as an assumption."""
    travelers = {t["id"]: t for t in scenario["travelers"]}
    tradeoffs = []
    seen = set()
    for wish_a, wish_b in OPPOSING_WISHES:
        side_a = [t for t in travelers.values() if wish_a in (t.get("wishes") or [])]
        side_b = [t for t in travelers.values() if wish_b in (t.get("wishes") or [])]
        for ta in side_a:
            for tb in side_b:
                if ta["id"] == tb["id"] or (ta["id"], tb["id"]) in seen:
                    continue
                seen.add((ta["id"], tb["id"]))
                hotels = _traveler_hotels(world, itinerary, ta["id"])
                quiet_ok = bool(hotels) and all(h["quiet"] for h in hotels)
                in_nightlife = "nightlife" in _traveler_activity_categories(world, itinerary, ta["id"])
                hotel_ids = "/".join(h["id"] for h in hotels) or "לא נמצאה רשומת לינה"
                if quiet_ok and not in_nightlife:
                    decision = (f'{ta["name"]} ישנ/ה במלון שקט ({hotel_ids}) ולא משתתפ/ת בפעילויות '
                                f'חיי לילה; {tb["name"]} מקבל/ת את פעילויות חיי הלילה בנפרד')
                    reason = "כל אחד מקבל את הסביבה שמתאימה לו, בלי להתפשר על הצד של האחר"
                elif quiet_ok and in_nightlife:
                    decision = (f'{ta["name"]} ישנ/ה במלון שקט ({hotel_ids}); יש פעילות אחת משותפת '
                                f'מקטגוריית nightlife שכל הקבוצה (כולל {ta["name"]}) משתתפת בה')
                    reason = ("הלינה - שם נמדד רצון השקט בפועל - עונה עליו במלואה; ההשתתפות "
                              "המשותפת באירוע החברתי הזה היא בחירה, לא פשרה על הלינה")
                else:
                    decision = f'הרצון לשקט של {ta["name"]} לא מומש'
                    reason = f'הלינה בפועל ({hotel_ids}) אינה מסומנת quiet=true'
                tradeoffs.append({
                    "traveler_id": ta["id"],
                    "issue": f'{ta["name"]} ביקש/ה {wish_a} ו{tb["name"]} ביקש/ה {wish_b} - רצונות מנוגדים',
                    "decision": decision,
                    "reason": reason,
                })
    return tradeoffs


def mealless_day_tradeoffs(world, scenario, destination):
    """Every calendar day of the trip where NOT A SINGLE food-category
    activity in `destination` is open at all (by its own `days` field) -
    a structural gap no itinerary choice can fix, so it must be documented
    regardless of which specific itinerary was proposed."""
    start, end = floor._d(scenario["trip"]["start_date"]), floor._d(scenario["trip"]["end_date"])
    food = [a for a in world["activities"] if a["city"] == destination and a["category"] == "food"]
    day_names = world["rules"]["days"]
    tradeoffs = []
    day = start
    while day <= end:
        dow = floor._dow(day)
        if not any(dow in a["days"] for a in food):
            closed = ", ".join(a["id"] for a in food if dow not in a["days"])
            tradeoffs.append({
                "issue": f'ביום {day_names[dow]} ({day}) אין אף מסעדה פתוחה ב-{destination}',
                "decision": "לא תוכננה ארוחה במסעדה ביום הזה",
                "reason": f'כל המסעדות ב-{destination} מקטגוריית food סגורות ביום הזה: {closed}',
            })
        day += dt.timedelta(days=1)
    return tradeoffs


def run_scenario(world, scenario):
    sid = scenario["scenario_id"]
    trace = []
    step = [0]

    def log(agent, action, summary, round_):
        step[0] += 1
        trace.append({
            "step": step[0], "agent": agent, "action": action,
            "summary": summary, "round": round_,
        })

    assessment = floor.assess_destinations(world, scenario)
    summary = "; ".join(
        f'{a["destination"]}: {"אפשרי (רצפת מחיר " + str(a["price_floor"]) + " ₪)" if a["possible"] else "חסום - " + a["block_reason"]}'
        for a in assessment
    )
    log("travel_agent", "propose", "בדיקת רצפת מחיר וחסמים לכל יעד, לפני כל הצעה: " + summary, 1)

    possible_destinations = {a["destination"] for a in assessment if a["possible"]}

    if not possible_destinations:
        violated = [f'{a["destination"]}: {a["block_reason"]}' for a in assessment]
        log("travel_agent", "veto", "בדיקה דטרמיניסטית (floor.py) מצאה שכל היעדים המותרים חסומים בהוכחה, "
            "עוד לפני כל הצעה: " + "; ".join(violated), 1)

        # The conclusion below is already proven by floor.py (every
        # destination was genuinely ruled out - a real impossibility, not a
        # guess). But the trace must still show the team actually working (validate.py requires
        # >=2 distinct agents in it) - so run one real round through the
        # full pipeline, against the original (unfiltered) destination
        # list, purely for an honest trace. Its outcome does not change the
        # violated_constraints/alternatives below, which come from floor.py.
        print(f"  [{sid}] all destinations floor-blocked - one real round through the team for the trace, then escalating...")
        itinerary, _ = call_itinerary(world, scenario, allowed_destinations=sorted(scenario["destinations_allowed"]))
        log("itinerary", "propose", f"{itinerary.get('destination')}: {itinerary.get('notes_for_other_agents', '')[:120]}", 1)
        proposed_dest = itinerary.get("destination")
        if scenario.get("abroad_only") and proposed_dest == "ETH":
            log("travel_agent", "veto", "abroad_only=true בתרחיש, אסור יעד מקומי (ETH)", 1)
        elif proposed_dest in scenario["destinations_allowed"]:
            budget_result, _, _ = call_budget(world, scenario, itinerary)
            log("budget", "veto" if budget_result["decision"] == "veto" else "approve",
                budget_result["veto_reason"] or f'תקציב תקין (לפי הסוכן): {budget_result["computed_total_ils"]} ₪', 1)
            access_result, _, _ = call_accessibility(world, scenario, itinerary)
            log("accessibility", "veto" if access_result["decision"] == "veto" else "approve",
                access_summary(access_result), 1)

        alternatives = build_proven_alternatives(world, scenario)
        question = build_question_from_alternatives(world, scenario, assessment, alternatives)
        log("travel_agent", "escalate", question, 1)
        plan = {
            "scenario_id": sid, "status": "infeasible",
            "violated_constraints": violated,
            "question_for_human": question,
            "alternatives": alternatives,
        }
        return plan, trace

    history = []
    itinerary, feedback, previous = None, None, None

    for round_ in range(1, MAX_ROUNDS + 1):
        print(f"  [{sid}] round {round_}: calling itinerary-agent...")
        itinerary, meta = call_itinerary(world, scenario, feedback=feedback, previous_proposal=previous,
                                          allowed_destinations=sorted(possible_destinations))
        log("itinerary", "propose" if round_ == 1 else "revise",
            f"{itinerary.get('destination')}: {itinerary.get('notes_for_other_agents', '')[:120]}", round_)

        dest_ok, dest_reason = destination_ok(itinerary, possible_destinations)
        if dest_ok:
            dest_ok, dest_reason = proposal_grounded(world, itinerary)
        if not dest_ok:
            log("travel_agent", "veto", dest_reason, round_)
            history.append({"round": round_, "itinerary": itinerary, "dest_ok": False,
                             "dest_reason": dest_reason, "hard": None, "access_result": None})
            feedback = dest_reason
            previous = itinerary
            continue

        print(f"  [{sid}] round {round_}: calling budget-agent...")
        budget_result, _, _ = call_budget(world, scenario, itinerary)
        log("budget", "veto" if budget_result["decision"] == "veto" else "approve",
            budget_result["veto_reason"] or f'תקציב תקין (לפי הסוכן): {budget_result["computed_total_ils"]} ₪', round_)

        print(f"  [{sid}] round {round_}: calling accessibility-agent...")
        access_result, _, _ = call_accessibility(world, scenario, itinerary)
        log("accessibility", "veto" if access_result["decision"] == "veto" else "approve",
            access_summary(access_result), round_)

        hard = checks.evaluate(world, scenario, itinerary, access_result)

        # A proposal is approved only if BOTH agents approved AND checks.py is
        # clean (rules.md). An agent's veto is binding even when checks.py
        # finds nothing - it goes back to the itinerary agent like any other.
        agent_vetoes = []
        if budget_result["decision"] == "veto":
            agent_vetoes.append(f'תקציב (סוכן): {budget_result["veto_reason"]}')
        if access_result["decision"] == "veto":
            agent_vetoes.append("נגישות/מגבלות (סוכן): " + access_summary(access_result))

        if hard["violations"] or agent_vetoes:
            feedback_parts = list(agent_vetoes)
            if hard["violations"]:
                reason = "בדיקה דטרמיניסטית מצאה הפרה (למרות אישור הסוכנים אם היה): " + "; ".join(hard["violations"])
                log("travel_agent", "veto", reason, round_)
                feedback_parts.append("בדיקה דטרמיניסטית: " + "; ".join(hard["violations"]))
            history.append({"round": round_, "itinerary": itinerary, "dest_ok": True,
                             "dest_reason": None, "hard": hard, "access_result": access_result,
                             "agent_vetoes": agent_vetoes})
            feedback = " | ".join(feedback_parts)
            previous = itinerary
            if round_ < MAX_ROUNDS:
                log("travel_agent", "revise", "מחזיר לתיקון אצל סוכן המסלול: " + feedback, round_)
            continue

        history.append({"round": round_, "itinerary": itinerary, "dest_ok": True,
                         "dest_reason": None, "hard": hard, "access_result": access_result})
        log("travel_agent", "approve", "התוכנית מוכנה (אושרה גם ע\"י הסוכנים וגם ע\"י הבדיקה הדטרמיניסטית)", round_)
        return assemble_feasible(world, scenario, itinerary, hard, access_result, trace, history)

    # 3 rounds exhausted, but floor.py did NOT rule out possible_destinations
    # (no hard block, no group/personal budget floor exceeded there) - that
    # is not the same as floor.py having proven a real itinerary exists, so
    # we can't tell from here whether the agents simply got tangled up or
    # whether there's a real constraint floor.py doesn't check yet (as
    # happened before with personal budget caps). Either way, writing
    # "infeasible" would be a false claim we have no proof for - raise
    # instead. See rules.md. Log the escalate event (with a real question)
    # into the trace before raising, so main() can still persist an honest
    # trace_<sid>.json even though no trip_plan is written.
    question = (
        f'לא הגענו להסכמה בין הסוכנים תוך {MAX_ROUNDS} סבבים, למרות שהבדיקה המקדימה (floor.py) לא '
        f'מצאה סיבה לחסום מראש את היעדים הבאים: {", ".join(sorted(possible_destinations))}. זה יכול '
        'להיות שהסוכנים פשוט לא הסתדרו עם זה, או שיש אילוץ אמיתי שהבדיקה המקדימה עדיין לא בודקת '
        '(כפי שקרה בעבר עם תקרה אישית, עד שתוקן). בכל מקרה אין לנו הוכחה שבאמת אי אפשר, ולכן לא '
        'נכתבה תוכנית "infeasible". רוצה שננסה שוב מיד, או שתרצי לעיין בהיסטוריית הסבבים (בקובץ '
        'ה-escalation) בעצמך קודם?'
    )
    log("travel_agent", "escalate", question, MAX_ROUNDS)
    raise NeedsEscalation(sid, sorted(possible_destinations), history, question, trace)


def access_summary(access_result):
    if access_result["decision"] == "approve":
        return "אין הפרות"
    return "; ".join(f"{v['traveler_id']}: {v['detail']}" for v in access_result["violations"])


def rejected_round_tradeoffs(final_destination, history):
    """Surface any earlier round that was vetoed before landing on the
    final, approved proposal - this is exactly the kind of resolved
    conflict tradeoffs should document, not only unmet wishes."""
    tradeoffs = []
    for h in history:
        dest = h["itinerary"].get("destination")
        if not h["dest_ok"]:
            tradeoffs.append({
                "issue": f'היעד {dest} נבדק כאפשרות',
                "decision": f'נפסל, ונבחר היעד {final_destination} במקום',
                "reason": h["dest_reason"],
            })
            continue
        # hard violations are the exact computed reason; an agent's own
        # wording is used only when the agent was the only one to veto.
        reasons = (h["hard"]["violations"] if h["hard"] else []) or h.get("agent_vetoes", [])
        if reasons:
            tradeoffs.append({
                "issue": f'ההצעה ליעד {dest} נפסלה בבדיקה (סוכנים ו/או דטרמיניסטית)',
                "decision": ("המסלול תוקן באותו יעד" if dest == final_destination
                             else f'נבחר היעד {final_destination} במקום'),
                "reason": "; ".join(reasons),
            })
    return tradeoffs


def assemble_feasible(world, scenario, itinerary, hard, access_result, trace, history):
    tradeoffs = rejected_round_tradeoffs(itinerary["destination"], history)
    for w in access_result.get("unmet_wishes", []):
        tradeoffs.append({
            "traveler_id": w["traveler_id"],
            "issue": f'{traveler_name(scenario, w["traveler_id"])} ביקש/ה {w["wish"]}',
            "decision": "לא נכלל בהצעה הנוכחית",
            "reason": w["note"],
        })
    tradeoffs += wish_conflict_tradeoffs(world, scenario, itinerary)
    tradeoffs += mealless_day_tradeoffs(world, scenario, itinerary["destination"])
    plan = {
        "scenario_id": scenario["scenario_id"],
        "status": "feasible",
        "destination": itinerary["destination"],
        "traveler_ids": itinerary["traveler_ids"],
        "transport": itinerary["transport"],
        "lodging": itinerary["lodging"],
        "days": itinerary["days"],
        "documents": access_result.get("required_documents", []),
        "budget": {"total": hard["total"], "by_category": hard["by_category"]},
        "tradeoffs": tradeoffs,
    }
    return plan, trace


def describe_alternative(world, scenario, alt):
    """One clause per alternative, built only from what is actually in
    `alt` - the real destination, the real computed price, and exactly
    what that alternative's relax key gives up. No generic catch-all
    phrase: every alternative the question mentions is one the human can
    actually pick from `alternatives[]`."""
    dest = alt["destination"]
    dest_name = world["rules"]["destinations"][dest]["name"]
    total = alt["budget"]["total"]
    relax_key = alt["relaxes"][0]
    if relax_key == "abroad_only":
        give_up = 'רק אם מוותרים על הדרישה שהטיול יהיה בחו"ל'
    elif relax_key == "passport":
        blockers = floor.passport_blocking_travelers(world, scenario, dest)
        names = ", ".join(traveler_name(scenario, b) for b in blockers) or "המטייל/ת החסומ/ה"
        give_up = f'רק אם הדרכון של {names} יחודש לפני הנסיעה'
    elif relax_key == "budget":
        # The number quoted here must be what THIS proposal actually costs
        # (per checks.py's own per-traveler computation, in alt["budget"]),
        # not floor.py's generic best-case floor for the destination - the
        # two can differ whenever the real itinerary's room/transport
        # assignment isn't the theoretical cheapest one.
        per_traveler = alt["budget"].get("per_traveler", {})
        tmap = {t["id"]: t for t in scenario["travelers"]}
        personal_over = [(traveler_name(scenario, tid), cost) for tid, cost in per_traveler.items()
                          if tmap[tid].get("personal_budget_ils") is not None and cost > tmap[tid]["personal_budget_ils"]]
        group_over = total > scenario["group_budget_ils"]
        if personal_over and group_over:
            parts = ", ".join(f'של {name} לפחות ל-{cost} ₪' for name, cost in personal_over)
            give_up = f'רק אם מגדילים גם את התקרה האישית {parts} וגם את התקציב הקבוצתי לפחות ל-{total} ₪'
        elif personal_over:
            parts = " ו".join(f'של {name} לפחות ל-{cost} ₪' for name, cost in personal_over)
            give_up = f'רק אם מגדילים את התקרה האישית {parts}'
        else:
            give_up = f'רק אם מגדילים את התקציב הקבוצתי לפחות ל-{total} ₪'
    elif relax_key == "everyone_travels":
        excluded = alt.get("excluded_traveler_id")
        name = traveler_name(scenario, excluded) if excluded else "מטייל/ת אחד/ת"
        give_up = f'רק בלי {name} בטיול'
    else:
        give_up = ""
    return f'{dest_name} ({dest}) ב-{total} ₪, {give_up}'


def build_question_from_alternatives(world, scenario, assessment, alternatives):
    tried = [f'{a["destination"]}: {a["block_reason"]}' for a in assessment]
    options = "; ".join(describe_alternative(world, scenario, alt) for alt in alternatives)
    return (
        "בדיקה דטרמיניסטית (לפני כל הצעה) מצאה שכל היעדים המותרים חסומים. "
        "מה בדקנו ולמה כל אחד נפסל: " + "; ".join(tried) + f'. יש {len(alternatives)} חלופות אפשריות: '
        + options + ". איזו מהן את מעדיפה?"
    )


def plan_from_hard(world, scenario, itinerary, hard, access_result, relax_keys, excluded_traveler_id=None):
    tradeoffs = []
    for w in access_result.get("unmet_wishes", []):
        tradeoffs.append({
            "traveler_id": w["traveler_id"],
            "issue": f'{traveler_name(scenario, w["traveler_id"])} ביקש/ה {w["wish"]}',
            "decision": "לא נכלל בהצעה הנוכחית",
            "reason": w["note"],
        })
    tradeoffs += wish_conflict_tradeoffs(world, scenario, itinerary)
    tradeoffs += mealless_day_tradeoffs(world, scenario, itinerary["destination"])
    plan = {
        "destination": itinerary["destination"],
        "traveler_ids": itinerary["traveler_ids"],
        "transport": itinerary["transport"],
        "lodging": itinerary["lodging"],
        "days": itinerary["days"],
        "documents": access_result.get("required_documents", []),
        "budget": {"total": hard["total"], "by_category": hard["by_category"], "per_traveler": hard["per_traveler"]},
        "tradeoffs": tradeoffs,
        "relaxes": sorted(relax_keys),
    }
    if excluded_traveler_id:
        plan["excluded_traveler_id"] = excluded_traveler_id
    return plan


def _empty_trip_days(scenario, itinerary):
    """Every calendar date of the trip with zero scheduled items - checked
    deterministically instead of just hoping the prompt's wording is
    enough, since an LLM call can silently leave a day empty even when
    asked not to."""
    have_items = {d["date"] for d in itinerary.get("days", []) if d.get("items")}
    start, end = floor._d(scenario["trip"]["start_date"]), floor._d(scenario["trip"]["end_date"])
    missing, day = [], start
    while day <= end:
        if day.isoformat() not in have_items:
            missing.append(day.isoformat())
        day += dt.timedelta(days=1)
    return missing


def build_targeted_alternative(world, scenario, relax_key, destination, exclude_traveler=None):
    """Builds one real itinerary (via the itinerary/budget/accessibility
    agents) for a destination that floor.py did NOT rule out under this
    exact relaxation - so the LLM call is only ever spent on a case that
    at least passed the cheap pre-check, never a guess. This does not
    guarantee a real itinerary exists; checks.py below still verifies it.
    Retries if checks.py finds an unrelated (non-relaxed) violation, since
    relaxing one dimension never excuses another, or if a day of the trip
    is left with zero scheduled activities."""
    work_scn = dict(scenario)
    relax = {relax_key}
    if relax_key == "abroad_only":
        work_scn["abroad_only"] = False
    elif relax_key == "everyone_travels" and exclude_traveler:
        work_scn["travelers"] = [t for t in scenario["travelers"] if t["id"] != exclude_traveler]

    feedback = (f'הצע את היעד {destination}, באופן שעומד בכל האילוצים (מדרגות, תזונה) לכל מי שברשימת '
                'המטיילים. תכנן לפחות פעילות אחת בכל יום מהטיול, כולל יום ההגעה ויום החזרה אם יש להם זמן '
                'פנוי - אם התקציב מצומצם, יש בעולם הנתונים גם פעילויות חינמיות (price_pp=0), תעדיף אותן.')
    if relax_key == "passport":
        feedback += " אל תתחשב בבעיית תוקף דרכון - זו חלופה שבה אנחנו בוחנים מה קורה אם היא נפתרת בנפרד."
    previous = None

    for _ in range(4):
        itinerary, _ = call_itinerary(world, work_scn, feedback=feedback, previous_proposal=previous,
                                       allowed_destinations=[destination])
        if itinerary.get("destination") != destination:
            feedback = f"נא להציע ספציפית את היעד {destination}."
            previous = itinerary
            continue
        budget_result, _, _ = call_budget(world, work_scn, itinerary)
        access_result, _, _ = call_accessibility(world, work_scn, itinerary)
        hard = checks.evaluate(world, work_scn, itinerary, access_result, relax=relax)
        if hard["violations"]:
            feedback = "תקן את זה ונסה שוב (בדיקה דטרמיניסטית מצאה): " + "; ".join(hard["violations"])
            previous = itinerary
            continue
        empty_days = _empty_trip_days(work_scn, itinerary)
        if empty_days:
            feedback = (f'יש ימים בלי אף פעילות מתוכננת: {", ".join(empty_days)}. הוסף לכל אחד מהימים '
                        'האלה לפחות פעילות אחת (אפשר חינמית, price_pp=0, אם התקציב מצומצם) - גם ליום '
                        'ההגעה/החזרה, אם נשאר בו זמן אחרי ההגעה/לפני היציאה. שימי לב לשעת ההגעה/היציאה '
                        'בפועל (אחרי זמן ההעברה, transfer_min) ולמשך המינימלי (duration_min) של הפעילות '
                        'שתבחרי - עדיף פעילות קצרה (כמו ארוחה, category food) ביום הגעה/חזרה.')
            previous = itinerary
            continue
        return plan_from_hard(world, work_scn, itinerary, hard, access_result, {relax_key},
                               excluded_traveler_id=exclude_traveler)
    return None


def _prioritize_everyone_travels(world, scenario, options):
    """Among 'everyone_travels' candidates, prefer excluding a traveler
    whose absence directly removes a real hard block (passport) or a
    personal-budget cap that can never be met - a concrete, explainable
    story ('without X, Y becomes possible') instead of an arbitrary pick
    of whoever's exclusion happens to lower the group size enough to
    clear the budget floor."""
    blocking = set()
    for dest in scenario["destinations_allowed"]:
        blocking |= set(floor.passport_blocking_travelers(world, scenario, dest))
        blocking |= {b[0] for b in floor.personal_budget_blocking_travelers(world, scenario, dest)}
    others = [o for o in options if o["relax_key"] != "everyone_travels"]
    et = [o for o in options if o["relax_key"] == "everyone_travels"]
    et.sort(key=lambda o: o["exclude_traveler"] not in blocking)
    return others + et


def build_proven_alternatives(world, scenario):
    """Replaces guessing from empirical agent failures: asks floor.py which
    (relax_key, destination) combinations are NOT RULED OUT under that
    relaxation, and only then spends an LLM call building a real itinerary
    for them - never a guarantee, just a candidate that passed the cheap
    pre-check. One alternative per distinct relax key (at most 4 - the
    full RELAX_KEYS set), so every key floor.py did not rule out is
    actually represented, not capped away before it gets a chance."""
    options = _prioritize_everyone_travels(world, scenario, floor.find_relax_options(world, scenario))
    alternatives = []
    seen_keys = set()
    for opt in options:
        if opt["relax_key"] in seen_keys:
            continue
        alt = build_targeted_alternative(world, scenario, opt["relax_key"], opt["destination"],
                                          exclude_traveler=opt["exclude_traveler"])
        if alt is not None:
            alternatives.append(alt)
            seen_keys.add(opt["relax_key"])

    if len(alternatives) < 2:
        raise RuntimeError(
            f"[{scenario['scenario_id']}] only built {len(alternatives)} alternative(s) that passed "
            "the pre-check, but an infeasible trip_plan needs at least 2. floor.find_relax_options "
            f"found {len(options)} candidate option(s) - investigate before re-running."
        )
    return alternatives


def write_escalation(exc):
    os.makedirs(ESCALATIONS_DIR, exist_ok=True)
    path = os.path.join(ESCALATIONS_DIR, f"escalation_{exc.scenario_id}.json")
    data = {
        "scenario_id": exc.scenario_id,
        "reason": ("3 סבבים נוצלו בלי הסכמה בין הסוכנים, אבל הבדיקה המקדימה (floor.py) לא מצאה סיבה "
                   "לחסום את היעדים הבאים מראש - ייתכן שהסוכנים פשוט לא הסתדרו, וייתכן שיש אילוץ "
                   "אמיתי שהבדיקה המקדימה עדיין לא בודקת. אין כאן הוכחה שבאמת אי אפשר, ולכן לא נכתב "
                   "trip_plan עם status infeasible."),
        "question_for_human": exc.question,
        "not_ruled_out_destinations": exc.possible_destinations,
        "history": [
            {
                "round": h["round"],
                "destination": h["itinerary"].get("destination"),
                "dest_ok": h["dest_ok"],
                "dest_reason": h.get("dest_reason"),
                "violations": h["hard"]["violations"] if h.get("hard") else None,
                "agent_vetoes": h.get("agent_vetoes", []),
            }
            for h in exc.history
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def main():
    import sys
    world = load_world()
    os.makedirs(OUTPUTS_DIR, exist_ok=True)
    ids = sys.argv[1:] or ("s1", "s2", "s3", "s4")
    failed = []
    for sid in ids:
        print(f"=== scenario {sid} ===")
        try:
            scenario = load_scenario(sid)
            plan, trace = run_scenario(world, scenario)
            with open(os.path.join(OUTPUTS_DIR, f"trip_plan_{sid}.json"), "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False, indent=2)
            with open(os.path.join(OUTPUTS_DIR, f"trace_{sid}.json"), "w", encoding="utf-8") as f:
                json.dump(trace, f, ensure_ascii=False, indent=2)
            print(f"  [{sid}] status={plan['status']}")
        except NeedsEscalation as exc:
            path = write_escalation(exc)
            with open(os.path.join(OUTPUTS_DIR, f"trace_{sid}.json"), "w", encoding="utf-8") as f:
                json.dump(exc.trace, f, ensure_ascii=False, indent=2)
            print(f"  !! [{sid}] NOT writing trip_plan (would be a dishonest 'infeasible'): {exc}")
            print(f"     escalation (with question_for_human) written to {os.path.relpath(path, REPO_ROOT)}")
            print(f"     trace_{sid}.json still written, so the team's work up to the escalation is visible")
            failed.append(sid)
        except Exception as ex:
            print(f"  !! [{sid}] FAILED, not written: {ex}")
            failed.append(sid)

    if failed:
        print(f"\n!! {len(failed)} scenario(s) failed: {', '.join(failed)}. "
              f"Re-run just those ids once fixed - other scenarios' outputs above are unaffected.")


if __name__ == "__main__":
    main()
