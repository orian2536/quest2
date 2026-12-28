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
    """Raised when 3 rounds are exhausted while floor.py has already proven
    at least one destination is possible - that is a pipeline bug (the
    agents got tangled up), not a genuine infeasibility, so main() must not
    write a trip_plan claiming impossibility. See rules.md."""
    def __init__(self, scenario_id, possible_destinations, history):
        self.scenario_id = scenario_id
        self.possible_destinations = possible_destinations
        self.history = history
        super().__init__(
            f"[{scenario_id}] 3 rounds exhausted but floor.py proved "
            f"{possible_destinations} possible - this is a bug, not infeasible"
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

        # The conclusion below is already proven by floor.py. But the trace
        # must still show the team actually working (validate.py requires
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
        question = build_question_from_assessment(scenario, assessment)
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

        if hard["violations"]:
            reason = "בדיקה דטרמיניסטית מצאה הפרה (למרות אישור הסוכנים אם היה): " + "; ".join(hard["violations"])
            log("travel_agent", "veto", reason, round_)
            history.append({"round": round_, "itinerary": itinerary, "dest_ok": True,
                             "dest_reason": None, "hard": hard, "access_result": access_result})
            feedback_parts = []
            if budget_result["decision"] == "veto":
                feedback_parts.append(f'תקציב (סוכן): {budget_result["veto_reason"]}')
            if access_result["decision"] == "veto":
                feedback_parts.append("נגישות/מגבלות (סוכן): " + access_summary(access_result))
            feedback_parts.append("בדיקה דטרמיניסטית: " + "; ".join(hard["violations"]))
            feedback = " | ".join(feedback_parts)
            previous = itinerary
            if round_ < MAX_ROUNDS:
                log("travel_agent", "revise", "מחזיר לתיקון אצל סוכן המסלול: " + feedback, round_)
            continue

        history.append({"round": round_, "itinerary": itinerary, "dest_ok": True,
                         "dest_reason": None, "hard": hard, "access_result": access_result})
        log("travel_agent", "approve", "התוכנית מוכנה (אושרה גם ע\"י הסוכנים וגם ע\"י הבדיקה הדטרמיניסטית)", round_)
        return assemble_feasible(scenario, itinerary, hard, access_result, trace, history)

    # 3 rounds exhausted. floor.py already proved possible_destinations is
    # non-empty, so this is a pipeline bug (the agents never converged on a
    # destination we know works), not a real infeasibility - raise instead
    # of writing a dishonest trip_plan. See rules.md.
    raise NeedsEscalation(sid, sorted(possible_destinations), history)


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
        if h["hard"] and h["hard"]["violations"]:
            tradeoffs.append({
                "issue": f'ההצעה ליעד {dest} נפסלה בבדיקה (סוכנים ו/או דטרמיניסטית)',
                "decision": ("המסלול תוקן באותו יעד" if dest == final_destination
                             else f'נבחר היעד {final_destination} במקום'),
                "reason": "; ".join(h["hard"]["violations"]),
            })
    return tradeoffs


def assemble_feasible(scenario, itinerary, hard, access_result, trace, history):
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
        "budget": {"total": hard["total"], "by_category": hard["by_category"]},
        "tradeoffs": tradeoffs,
    }
    return plan, trace


def build_question_from_assessment(scenario, assessment):
    tried = [f'{a["destination"]}: {a["block_reason"]}' for a in assessment]
    return (
        "בדיקה דטרמיניסטית (לפני כל הצעה) מצאה שכל היעדים המותרים חסומים. "
        "מה בדקנו ולמה כל אחד נפסל: " + "; ".join(tried) + ". "
        "איך את רוצה להתקדם - להגדיל את התקציב, לוותר על כך שכולם חייבים להגיע, "
        "להתפשר על דרישת 'רק בחו\"ל', או משהו אחר?"
    )


def plan_from_hard(itinerary, hard, access_result, relax_keys):
    tradeoffs = []
    for w in access_result.get("unmet_wishes", []):
        tradeoffs.append({
            "traveler_id": w["traveler_id"],
            "issue": f'{w["traveler_id"]} ביקש/ה {w["wish"]}',
            "decision": "לא נכלל בהצעה הנוכחית",
            "reason": w["note"],
        })
    return {
        "destination": itinerary["destination"],
        "traveler_ids": itinerary["traveler_ids"],
        "transport": itinerary["transport"],
        "lodging": itinerary["lodging"],
        "days": itinerary["days"],
        "documents": access_result.get("required_documents", []),
        "budget": {"total": hard["total"], "by_category": hard["by_category"]},
        "tradeoffs": tradeoffs,
        "relaxes": sorted(relax_keys),
    }


def build_targeted_alternative(world, scenario, relax_key, destination, exclude_traveler=None):
    """Builds one real itinerary (via the itinerary/budget/accessibility
    agents) for a destination that floor.py has already PROVEN becomes
    possible under this exact relaxation - so the LLM call is only ever
    spent on a case we already know has a real chance, never a guess.
    Retries once if checks.py finds an unrelated (non-relaxed) violation,
    since relaxing one dimension never excuses another."""
    work_scn = dict(scenario)
    relax = {relax_key}
    if relax_key == "abroad_only":
        work_scn["abroad_only"] = False
    elif relax_key == "everyone_travels" and exclude_traveler:
        work_scn["travelers"] = [t for t in scenario["travelers"] if t["id"] != exclude_traveler]

    feedback = f'הצע את היעד {destination}, באופן שעומד בכל האילוצים (מדרגות, תזונה) לכל מי שברשימת המטיילים.'
    if relax_key == "passport":
        feedback += " אל תתחשב בבעיית תוקף דרכון - זו חלופה שבה אנחנו בוחנים מה קורה אם היא נפתרת בנפרד."
    previous = None

    for _ in range(2):
        itinerary, _ = call_itinerary(world, work_scn, feedback=feedback, previous_proposal=previous,
                                       allowed_destinations=[destination])
        if itinerary.get("destination") != destination:
            feedback = f"נא להציע ספציפית את היעד {destination}."
            previous = itinerary
            continue
        budget_result, _, _ = call_budget(world, work_scn, itinerary)
        access_result, _, _ = call_accessibility(world, work_scn, itinerary)
        hard = checks.evaluate(world, work_scn, itinerary, access_result, relax=relax)
        if not hard["violations"]:
            return plan_from_hard(itinerary, hard, access_result, {relax_key})
        feedback = "תקן את זה ונסה שוב (בדיקה דטרמיניסטית מצאה): " + "; ".join(hard["violations"])
        previous = itinerary
    return None


def build_proven_alternatives(world, scenario):
    """Replaces guessing from empirical agent failures: asks floor.py which
    (relax_key, destination) combinations are PROVEN to become possible,
    and only then spends an LLM call building a real itinerary for them."""
    options = floor.find_relax_options(world, scenario)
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
            f"[{scenario['scenario_id']}] only built {len(alternatives)} proven alternative(s), "
            "but an infeasible trip_plan needs at least 2. floor.find_relax_options found "
            f"{len(options)} candidate option(s) - investigate before re-running."
        )
    return alternatives[:3]


def write_escalation(exc):
    os.makedirs(ESCALATIONS_DIR, exist_ok=True)
    path = os.path.join(ESCALATIONS_DIR, f"escalation_{exc.scenario_id}.json")
    data = {
        "scenario_id": exc.scenario_id,
        "reason": ("3 סבבים נוצלו בלי הסכמה בין הסוכנים, אבל floor.py כבר הוכיח שהיעדים הבאים "
                   "אפשריים מבחינת דרכון/abroad_only/תקציב - זה באג בצנרת (prompt/agent), לא חוסר "
                   "אפשרות אמיתי, ולכן לא נכתב trip_plan עם status infeasible."),
        "proven_possible_destinations": exc.possible_destinations,
        "history": [
            {
                "round": h["round"],
                "destination": h["itinerary"].get("destination"),
                "dest_ok": h["dest_ok"],
                "dest_reason": h.get("dest_reason"),
                "violations": h["hard"]["violations"] if h.get("hard") else None,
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
            print(f"  !! [{sid}] NOT writing trip_plan (would be a dishonest 'infeasible'): {exc}")
            print(f"     escalation written to {os.path.relpath(path, REPO_ROOT)}")
            failed.append(sid)
        except Exception as ex:
            print(f"  !! [{sid}] FAILED, not written: {ex}")
            failed.append(sid)

    if failed:
        print(f"\n!! {len(failed)} scenario(s) failed: {', '.join(failed)}. "
              f"Re-run just those ids once fixed - other scenarios' outputs above are unaffected.")


if __name__ == "__main__":
    main()
