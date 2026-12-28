"""
Runs the EXISTING team (stage4_travel_agent.run_scenario, unmodified) on
scenario files that live outside instructions_and_data/scenarios/ - e.g.
this directory's x1.json/x2.json. No prompt, agent, or checks.py logic is
touched. The only new behavior is loading a scenario from an arbitrary file
path instead of by id, and writing results only under unseen_tests/results/
- never to your_solution/outputs/ (which must stay at exactly 8 files) and
never to yourProjectCode/escalations/ (stage4_travel_agent.write_escalation's
hardcoded path) either.

Run (from this directory): python run_unseen.py x1.json x2.json
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(HERE, "..", "src")
RESULTS_DIR = os.path.join(HERE, "results")

sys.path.insert(0, SRC_DIR)

from world import load_world  # noqa: E402
from stage4_travel_agent import run_scenario, NeedsEscalation  # noqa: E402


def load_scenario_from_path(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def escalation_to_dict(exc):
    """Same shape as stage4_travel_agent.write_escalation()'s JSON - just
    serialized here instead, so it lands under RESULTS_DIR, not the
    hardcoded yourProjectCode/escalations/ directory that function writes to."""
    return {
        "scenario_id": exc.scenario_id,
        "reason": ("3 סבבים נוצלו בלי הסכמה בין הסוכנים, למרות שהבדיקה המקדימה (floor.py) לא מצאה "
                   "סיבה לחסום מראש את היעדים הבאים. זה יכול להיות שהסוכנים פשוט לא הסתדרו עם זה, "
                   "או שיש אילוץ אמיתי שהבדיקה המקדימה עדיין לא בודקת. בכל מקרה אין הוכחה שבאמת אי "
                   "אפשר, ולכן לא נכתב trip_plan עם status infeasible."),
        "question_for_human": exc.question,
        "not_ruled_out_destinations": exc.possible_destinations,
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


def main():
    world = load_world()
    os.makedirs(RESULTS_DIR, exist_ok=True)
    args = sys.argv[1:] or ["x1.json", "x2.json"]
    for arg in args:
        path = arg if os.path.isabs(arg) else os.path.join(HERE, arg)
        scenario = load_scenario_from_path(path)
        sid = scenario["scenario_id"]
        print(f"=== scenario {sid} ({os.path.basename(path)}) ===")
        try:
            plan, trace = run_scenario(world, scenario)
            with open(os.path.join(RESULTS_DIR, f"trip_plan_{sid}.json"), "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False, indent=2)
            with open(os.path.join(RESULTS_DIR, f"trace_{sid}.json"), "w", encoding="utf-8") as f:
                json.dump(trace, f, ensure_ascii=False, indent=2)
            print(f"  [{sid}] status={plan['status']}")
        except NeedsEscalation as exc:
            with open(os.path.join(RESULTS_DIR, f"trace_{sid}.json"), "w", encoding="utf-8") as f:
                json.dump(exc.trace, f, ensure_ascii=False, indent=2)
            with open(os.path.join(RESULTS_DIR, f"escalation_{sid}.json"), "w", encoding="utf-8") as f:
                json.dump(escalation_to_dict(exc), f, ensure_ascii=False, indent=2)
            print(f"  !! [{sid}] NOT writing trip_plan (would be a dishonest 'infeasible'): {exc}")
        except Exception as ex:
            print(f"  !! [{sid}] FAILED, not written: {ex}")
            raise


if __name__ == "__main__":
    main()
