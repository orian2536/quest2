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
Constraints) are the real `claude` CLI calls, via agents.py.
"""
import json
import os

from agents import call_itinerary, call_budget, call_accessibility, extract_relevant
from world import load_world, load_scenario, OUTPUTS_DIR

MAX_ROUNDS = 3
RELAX_KEYS = {"budget", "passport", "abroad_only", "everyone_travels"}
REQUIRED_ITINERARY_FIELDS = ("destination", "traveler_ids", "transport", "lodging", "days")


def destination_ok(scenario, destination):
    if destination not in scenario["destinations_allowed"]:
        return False, f'היעד "{destination}" לא ברשימת destinations_allowed', None
    if scenario.get("abroad_only") and destination == "ETH":
        return False, "abroad_only=true בתרחיש הזה, אסור יעד מקומי (ETH)", "abroad_only"
    return True, None, None


def proposal_ok(world, itinerary):
    """Checks the itinerary proposal is well-formed enough to hand to the
    other agents at all - missing fields or ids that don't exist in the
    data package are not something any relax key excuses (same as a
    steps/dietary violation), so they're treated like a destination veto:
    skip straight to a revise round instead of risking a crash deeper in
    assemble_feasible/plan_from_round or a silently wrong computation."""
    missing_fields = [f for f in REQUIRED_ITINERARY_FIELDS if f not in itinerary]
    if missing_fields:
        return False, f'ההצעה חסרה שדות חובה: {", ".join(missing_fields)}'
    _, missing_ids = extract_relevant(world, itinerary)
    if missing_ids:
        return False, f'ההצעה מתייחסת למזהים שלא קיימים בחבילת הנתונים: {", ".join(missing_ids)}'
    return True, None


def access_summary(access_result):
    if access_result["decision"] == "approve":
        return "אין הפרות"
    return "; ".join(f"{v['traveler_id']}: {v['detail']}" for v in access_result["violations"])


def is_clean_for_key(h, key):
    """True only if relaxing exactly `key` is enough to make this round's
    real result pass every check - i.e. every OTHER check already passed."""
    if not h["dest_ok"]:
        return h["dest_relax"] == key and h["budget_result"] is None and h["access_result"] is None
    budget_ok = h["budget_result"]["decision"] == "approve" or key == "budget"
    if not budget_ok:
        return False
    access = h["access_result"]
    if access["decision"] == "approve":
        return True
    if key != "passport":
        return False
    return all(v["rule"] == "passport" for v in access["violations"])


def traveler_name(scenario, traveler_id):
    for t in scenario["travelers"]:
        if t["id"] == traveler_id:
            return t["name"]
    return traveler_id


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

    log("travel_agent", "propose", "פותח משימה ומחלק לסוכנים", 1)

    history = []
    itinerary, feedback, previous = None, None, None

    for round_ in range(1, MAX_ROUNDS + 1):
        print(f"  [{sid}] round {round_}: calling itinerary-agent...")
        itinerary, meta = call_itinerary(world, scenario, feedback=feedback, previous_proposal=previous)
        log("itinerary", "propose" if round_ == 1 else "revise",
            f"{itinerary.get('destination')}: {itinerary.get('notes_for_other_agents', '')[:120]}", round_)

        dest_ok, dest_reason, dest_relax = destination_ok(scenario, itinerary.get("destination"))
        if dest_ok:
            shape_ok, shape_reason = proposal_ok(world, itinerary)
            if not shape_ok:
                dest_ok, dest_reason, dest_relax = False, shape_reason, None

        if not dest_ok:
            log("travel_agent", "veto", dest_reason, round_)
            history.append({"round": round_, "itinerary": itinerary, "dest_ok": False,
                             "dest_reason": dest_reason, "dest_relax": dest_relax,
                             "budget_result": None, "access_result": None})
            feedback = dest_reason
            previous = itinerary
            continue

        print(f"  [{sid}] round {round_}: calling budget-agent...")
        budget_result, meta, _ = call_budget(world, scenario, itinerary)
        log("budget", "veto" if budget_result["decision"] == "veto" else "approve",
            budget_result["veto_reason"] or f'תקציב תקין: {budget_result["computed_total_ils"]} ₪', round_)

        print(f"  [{sid}] round {round_}: calling accessibility-agent...")
        access_result, meta, _ = call_accessibility(world, scenario, itinerary)
        log("accessibility", "veto" if access_result["decision"] == "veto" else "approve",
            access_summary(access_result), round_)

        history.append({"round": round_, "itinerary": itinerary, "dest_ok": True,
                         "dest_reason": None, "dest_relax": None,
                         "budget_result": budget_result, "access_result": access_result})

        if budget_result["decision"] == "approve" and access_result["decision"] == "approve":
            log("travel_agent", "approve", "התוכנית מוכנה", round_)
            return assemble_feasible(scenario, itinerary, budget_result, access_result, trace, history)

        parts = []
        if budget_result["decision"] == "veto":
            parts.append(f'תקציב: {budget_result["veto_reason"]}')
        if access_result["decision"] == "veto":
            parts.append("נגישות/מגבלות: " + access_summary(access_result))
        feedback = " | ".join(parts)
        previous = itinerary

        if round_ < MAX_ROUNDS:
            log("travel_agent", "revise", "מחזיר לתיקון אצל סוכן המסלול: " + feedback, round_)

    # 3 rounds exhausted, still vetoed -> infeasible
    question = build_question(scenario, history)
    log("travel_agent", "escalate", question, MAX_ROUNDS)
    return assemble_infeasible(world, scenario, history, question, trace)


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
        if h["access_result"] and h["access_result"]["decision"] == "veto":
            tradeoffs.append({
                "issue": f'ההצעה ליעד {dest} נפסלה בבדיקת נגישות/אילוצים אישיים',
                "decision": ("המסלול תוקן באותו יעד" if dest == final_destination
                             else f'נבחר היעד {final_destination} במקום'),
                "reason": access_summary(h["access_result"]),
            })
        if h["budget_result"] and h["budget_result"]["decision"] == "veto":
            tradeoffs.append({
                "issue": f'ההצעה ליעד {dest} נפסלה בבדיקת תקציב',
                "decision": ("המסלול תוקן באותו יעד" if dest == final_destination
                             else f'נבחר היעד {final_destination} במקום'),
                "reason": h["budget_result"]["veto_reason"],
            })
    return tradeoffs


def assemble_feasible(scenario, itinerary, budget_result, access_result, trace, history):
    tradeoffs = rejected_round_tradeoffs(itinerary["destination"], history)
    for w in access_result.get("unmet_wishes", []):
        tradeoffs.append({
            "traveler_id": w["traveler_id"],
            "issue": f'{traveler_name(scenario, w["traveler_id"])} ביקש/ה {w["wish"]}',
            "decision": "לא נכלל בהצעה הנוכחית",
            "reason": w["note"],
        })
    plan = {
        "scenario_id": scenario["scenario_id"],
        "status": "feasible",
        "destination": itinerary["destination"],
        "traveler_ids": itinerary["traveler_ids"],
        "transport": itinerary["transport"],
        "lodging": itinerary["lodging"],
        "days": itinerary["days"],
        "documents": access_result.get("required_documents", []),
        "budget": {"total": budget_result["computed_total_ils"], "by_category": budget_result["breakdown"]},
        "tradeoffs": tradeoffs,
    }
    return plan, trace


def build_question(scenario, history):
    tried = []
    for h in history:
        if not h["dest_ok"]:
            tried.append(f'{h["itinerary"].get("destination")}: {h["dest_reason"]}')
        else:
            reasons = []
            if h["budget_result"]["decision"] == "veto":
                reasons.append(h["budget_result"]["veto_reason"])
            if h["access_result"]["decision"] == "veto":
                reasons.append(access_summary(h["access_result"]))
            tried.append(f'{h["itinerary"].get("destination")}: ' + " | ".join(reasons))
    return (
        "לא נמצאה תוכנית שמתאימה לכל חמשת המטיילים תוך 3 סבבים. "
        "מה שניסינו ולמה זה לא עבד: " + "; ".join(tried) + ". "
        "איך את רוצה להתקדם - להגדיל את התקציב, לוותר על כך שכולם חייבים להגיע, "
        "להתפשר על דרישת 'רק בחו\"ל', או משהו אחר?"
    )


def assemble_infeasible(world, scenario, history, question, trace):
    violated = []
    for h in history:
        dest = h["itinerary"].get("destination")
        if not h["dest_ok"]:
            violated.append(f'{dest}: {h["dest_reason"]}')
            continue
        if h["budget_result"]["decision"] == "veto":
            violated.append(f'{dest} - תקציב: {h["budget_result"]["veto_reason"]}')
        if h["access_result"]["decision"] == "veto":
            violated.append(f'{dest} - נגישות: {access_summary(h["access_result"])}')

    alternatives = build_alternatives(world, scenario, history)

    plan = {
        "scenario_id": scenario["scenario_id"],
        "status": "infeasible",
        "violated_constraints": violated,
        "question_for_human": question,
        "alternatives": alternatives,
    }
    return plan, trace


def plan_from_round(scenario, h, relax_keys):
    itinerary = h["itinerary"]
    tradeoffs = []
    if h["access_result"]:
        for w in h["access_result"].get("unmet_wishes", []):
            tradeoffs.append({
                "traveler_id": w["traveler_id"],
                "issue": f'{traveler_name(scenario, w["traveler_id"])} ביקש/ה {w["wish"]}',
                "decision": "לא נכלל בהצעה הנוכחית",
                "reason": w["note"],
            })
    budget_block = {"total": 0, "by_category": {}}
    if h["budget_result"]:
        budget_block = {
            "total": h["budget_result"]["computed_total_ils"],
            "by_category": h["budget_result"]["breakdown"],
        }
    return {
        "destination": itinerary["destination"],
        "traveler_ids": itinerary["traveler_ids"],
        "transport": itinerary["transport"],
        "lodging": itinerary["lodging"],
        "days": itinerary["days"],
        "documents": h["access_result"].get("required_documents", []) if h["access_result"] else [],
        "budget": budget_block,
        "tradeoffs": tradeoffs,
        "relaxes": sorted(relax_keys),
    }


def build_targeted_alternative(world, scenario, relax_key, hint_destination=None, exclude_traveler=None):
    """One-off, focused propose+check (not the full 3-round loop) under a
    scenario variant where exactly `relax_key` is set aside. Retries once
    if an unrelated (non-relaxed) violation shows up, since that must
    still be fixed by re-proposing - relaxing one dimension never excuses
    an unrelated one."""
    work_scn = dict(scenario)
    if relax_key == "abroad_only":
        work_scn["abroad_only"] = False
    elif relax_key == "everyone_travels" and exclude_traveler:
        work_scn["travelers"] = [t for t in scenario["travelers"] if t["id"] != exclude_traveler]

    feedback, previous = None, None
    if hint_destination:
        feedback = f'הצע את היעד {hint_destination}, באופן שעומד בכל האילוצים (מדרגות, תזונה) לכל מי שברשימת המטיילים.'
        if relax_key == "passport":
            feedback += " אל תתחשב בבעיית תוקף דרכון - זו חלופה שבה אנחנו בוחנים מה קורה אם היא נפתרת בנפרד."

    for _ in range(2):
        itinerary, _ = call_itinerary(world, work_scn, feedback=feedback, previous_proposal=previous)
        if relax_key == "abroad_only" and itinerary.get("destination") != "ETH":
            feedback = "נא להציע ספציפית את היעד ETH (מקומי)."
            previous = itinerary
            continue
        budget_result, _, _ = call_budget(world, work_scn, itinerary)
        access_result, _, _ = call_accessibility(world, work_scn, itinerary)
        other_violations = [
            v for v in access_result.get("violations", [])
            if not (relax_key == "passport" and v["rule"] == "passport")
        ]
        budget_ok = budget_result["decision"] == "approve" or relax_key == "budget"
        if not other_violations and budget_ok:
            h = {"itinerary": itinerary, "dest_ok": True, "budget_result": budget_result,
                 "access_result": access_result, "dest_relax": None}
            return plan_from_round(scenario, h, {relax_key})
        feedback = "תקן את זה ונסה שוב: " + "; ".join(
            f'{v["traveler_id"]}: {v["detail"]}' for v in other_violations
        )
        previous = itinerary
    return None


def build_alternatives(world, scenario, history):
    """First tries to reuse rounds already run in the main loop for free -
    a round only qualifies if relaxing that one dimension is truly enough
    to make it pass every other check (see is_clean_for_key). Anything not
    covered that way gets one dedicated targeted call."""
    alternatives = []
    covered = set()

    candidate_keys = set()
    passport_traveler, passport_destination = None, None
    for h in history:
        if h["budget_result"] and h["budget_result"]["decision"] == "veto":
            candidate_keys.add("budget")
        if h["access_result"] and h["access_result"]["decision"] == "veto":
            for v in h["access_result"]["violations"]:
                if v["rule"] == "passport":
                    candidate_keys.add("passport")
                    candidate_keys.add("everyone_travels")
                    passport_traveler = v["traveler_id"]
                    passport_destination = h["itinerary"].get("destination")
    if scenario.get("abroad_only"):
        candidate_keys.add("abroad_only")

    for key in candidate_keys:
        for h in history:
            if is_clean_for_key(h, key):
                alternatives.append(plan_from_round(scenario, h, {key}))
                covered.add(key)
                break

    for key in candidate_keys - covered:
        print(f"  [{scenario['scenario_id']}] building targeted alternative: relax {key}...")
        hint_dest = passport_destination if key in ("passport", "everyone_travels") else None
        alt = build_targeted_alternative(
            world, scenario, key,
            hint_destination=hint_dest,
            exclude_traveler=passport_traveler if key == "everyone_travels" else None,
        )
        if alt is not None:
            alternatives.append(alt)
            covered.add(key)

    # validate.py requires at least 2 alternatives. If the candidate keys
    # found above weren't enough, broaden to any other relax key rather
    # than silently submitting a plan that fails that hard check.
    for key in RELAX_KEYS - covered:
        if len(alternatives) >= 2:
            break
        print(f"  [{scenario['scenario_id']}] fewer than 2 alternatives so far - "
              f"trying broader relax key {key}...")
        alt = build_targeted_alternative(world, scenario, key)
        if alt is not None:
            alternatives.append(alt)
            covered.add(key)

    if len(alternatives) < 2:
        raise RuntimeError(
            f"[{scenario['scenario_id']}] only built {len(alternatives)} alternative(s), "
            "but an infeasible trip_plan needs at least 2. Refusing to write a plan "
            "that would fail validate.py - investigate and re-run."
        )

    return alternatives[:3]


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
        except Exception as ex:
            print(f"  !! [{sid}] FAILED, not written: {ex}")
            failed.append(sid)

    if failed:
        print(f"\n!! {len(failed)} scenario(s) failed: {', '.join(failed)}. "
              f"Re-run just those ids once fixed - other scenarios' outputs above are unaffected.")


if __name__ == "__main__":
    main()
