"""
Builds viewer.html: embeds the real outputs/trip_plan_s*.json + trace_s*.json
(the evidence/ real-veto trace, and the unseen_tests/ x1/x2 run, if present)
directly into a single self-contained HTML file next to this script. No
server, no external libraries - open viewer.html by double-click.

Run: python build_viewer.py   (from this directory)
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(HERE, "src")
OUTPUTS_DIR = os.path.join(HERE, "..", "outputs")
EVIDENCE_DIR = os.path.join(HERE, "evidence")
UNSEEN_DIR = os.path.join(HERE, "unseen_tests")
UNSEEN_RESULTS_DIR = os.path.join(UNSEEN_DIR, "results")

sys.path.insert(0, SRC_DIR)

from world import load_world, load_scenario  # noqa: E402
from stage4_travel_agent import traveler_name  # noqa: E402

SCENARIO_IDS = ["s1", "s2", "s3", "s4"]
UNSEEN_SCENARIO_IDS = ["x1", "x2"]

RELAX_LABELS = {
    "abroad_only": 'ויתור על הדרישה שהטיול יהיה בחו"ל',
    "passport": "בתנאי שהדרכון החוסם יחודש לפני הנסיעה",
    "budget": "בתנאי שהתקציב יוגדל (קבוצתי ו/או אישי)",
    "everyone_travels": "בלי אחד המטיילים בטיול",
}

# Text fragments that appear ONLY in travel_agent-authored summaries that
# represent a run of floor.py (the pre-proposal destination/price check) or
# checks.py (the post-round hard-constraint recheck) - copied verbatim from
# the exact strings stage4_travel_agent.py logs, so this is the one place
# that has to know them, instead of duplicating pattern-matching in the
# client-side JS. Restricted to propose/veto/approve (never escalate),
# since escalate's own question text can quote floor.py's conclusion
# ("...הבדיקה המקדימה (floor.py) לא מצאה...") without itself BEING a
# floor.py check running at that step.
FLOOR_MARKERS = ("רצפת מחיר", "(floor.py)", "הבדיקה המקדימה", "אסור יעד מקומי")
CHECKS_MARKERS = ("בדיקה דטרמיניסטית מצאה הפרה", "הבדיקה הדטרמיניסטית")
GATE_ACTIONS = ("propose", "veto", "approve")


def classify_event(event):
    """Returns (gate, spoke_edge, edge_direction) for one trace event -
    everything the viewer's node-graph needs to pick a shape (agent circle
    vs. code-gate hexagon) and animate a moving dot along the right
    hub<->spoke edge, in the right direction.
    gate: "floor" | "checks" | None.
    spoke_edge: which of itinerary/budget/accessibility the hub<->spoke
    line belongs to, or None (floor.py/checks.py gates and travel_agent's
    other internal actions - propose/approve/escalate - never animate a
    line; only the hub and, if set, the gate pulse in place).
    edge_direction: "in" (spoke -> hub: the agent reporting its result)
    or "out" (hub -> itinerary: a veto always becomes next round's
    feedback to the itinerary agent specifically - see rules.md)."""
    agent, action, summary = event["agent"], event["action"], event["summary"]
    gate = None
    if agent == "travel_agent" and action in GATE_ACTIONS:
        if any(p in summary for p in FLOOR_MARKERS):
            gate = "floor"
        elif any(p in summary for p in CHECKS_MARKERS):
            gate = "checks"
    if agent in ("itinerary", "budget", "accessibility"):
        return gate, agent, "in"
    if agent == "travel_agent" and action == "veto":
        return gate, "itinerary", "out"
    return gate, None, None


def augment_events(trace):
    out = []
    for e in trace:
        gate, spoke_edge, edge_direction = classify_event(e)
        out.append({**e, "gate": gate, "spoke_edge": spoke_edge, "edge_direction": edge_direction})
    return out


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def destination_label(world, dest_code):
    return world["rules"]["destinations"][dest_code]["name"]


def build_alternative_entry(world, scenario, alt):
    dest = alt.get("destination")
    excluded = alt.get("excluded_traveler_id")
    excluded_name = traveler_name(scenario, excluded) if excluded else None
    relaxes = alt.get("relaxes", [])

    def relax_label(r):
        if r == "everyone_travels" and excluded_name:
            return f"בלי {excluded_name} בטיול"
        return RELAX_LABELS.get(r, r)

    return {
        "destination": dest,
        "destination_label": destination_label(world, dest) if dest else None,
        "total_cost_ils": alt.get("budget", {}).get("total"),
        "relaxes": relaxes,
        "relax_labels": [relax_label(r) for r in relaxes],
        "excluded_traveler_name": traveler_name(scenario, excluded) if excluded else None,
        "tradeoffs": alt.get("tradeoffs", []),
        "day_item_counts": [len(d.get("items", [])) for d in alt.get("days", [])],
    }


def build_scenario_entry(world, sid, scenario, plan, trace, group):
    entry = {
        "id": sid,
        "group": group,
        "title": scenario["title"],
        "story": scenario["story"],
        "budget_ils": scenario["group_budget_ils"],
        "abroad_only": scenario["abroad_only"],
        "status": plan["status"],
        "events": augment_events(trace),
    }

    if plan["status"] == "feasible":
        dest = plan["destination"]
        entry["destination"] = dest
        entry["destination_label"] = destination_label(world, dest)
        entry["total_cost_ils"] = plan["budget"]["total"]
        entry["by_category_ils"] = plan["budget"]["by_category"]
        entry["tradeoffs"] = plan.get("tradeoffs", [])
        entry["day_item_counts"] = [len(d.get("items", [])) for d in plan.get("days", [])]
    else:
        entry["violated_constraints"] = plan.get("violated_constraints", [])
        entry["question_for_human"] = plan.get("question_for_human")
        entry["alternatives"] = [
            build_alternative_entry(world, scenario, a) for a in plan.get("alternatives", [])
        ]

    # The displayed step count must exactly equal the trace's own event
    # count - guaranteed here because entry["events"] is built from `trace`
    # with one augmented copy per event, never filtered or deduped.
    assert len(entry["events"]) == len(trace), (sid, len(entry["events"]), len(trace))
    return entry


def build_evidence_entry():
    path = os.path.join(EVIDENCE_DIR, "trace_s2_real_veto_2026-12-21.json")
    if not os.path.exists(path):
        return None
    events = load_json(path)
    entry = {
        "id": "evidence_s2",
        "label": 'ריצה קודמת (לפני תיקון) - תרחיש s2, 2026-12-21',
        "title": "ראיה: וטו אמיתי מריצה קודמת (commit 967243333acca1abd7e3c3e730667cd4ef4920a7)",
        "note": (
            "ריצה אמיתית ישנה של תרחיש s2, משוחזרת בלי שינוי מהיסטוריית git "
            "(ראו evidence/README.md). כאן רואים וטו אמיתי: סוכן הנגישות פוסל "
            "הצעה ליעד אתונה (ATH) בגלל מדרגות שחורגות ממגבלת דנה ודרכון שפג "
            "אצל יעל, וסוכן הנסיעות מחזיר לתיקון - סוכן המסלול עובר ליעד אילת "
            "(ETH) בסבב 2, שם שתי הבעיות נעלמות, וזה מאושר. בגרסה הנוכחית של "
            "הקוד, floor.py בודק חסמים ברמת היעד כאלה מראש, לפני ההצעה "
            "הראשונה - ולכן וטו בגלל בחירת יעד שגויה כבר לא קורה בפועל. אבל "
            "וטו עדיין יכול לקרות על טעויות תזמון בתוך יעד תקין - בדיוק מה "
            "שקרה בריצה האחרונה של s1 (ראו evidence/README.md ואת סבב 1 של "
            "s1 בצופה)."
        ),
        "events": augment_events(events),
        "outcome_label": "אילת (ETH) - אושר בסבב 2, אחרי וטו אמיתי בסבב 1",
    }
    assert len(entry["events"]) == len(events)
    return entry


def main():
    world = load_world()
    scenarios = []
    for sid in SCENARIO_IDS:
        scenario = load_scenario(sid)
        plan = load_json(os.path.join(OUTPUTS_DIR, f"trip_plan_{sid}.json"))
        trace = load_json(os.path.join(OUTPUTS_DIR, f"trace_{sid}.json"))
        scenarios.append(build_scenario_entry(world, sid, scenario, plan, trace, group="main"))

    for sid in UNSEEN_SCENARIO_IDS:
        scenario = load_json(os.path.join(UNSEEN_DIR, f"{sid}.json"))
        plan = load_json(os.path.join(UNSEEN_RESULTS_DIR, f"trip_plan_{sid}.json"))
        trace = load_json(os.path.join(UNSEEN_RESULTS_DIR, f"trace_{sid}.json"))
        scenarios.append(build_scenario_entry(world, sid, scenario, plan, trace, group="unseen"))

    evidence = build_evidence_entry()

    traveler_names = {t["id"]: t["name"] for t in load_scenario("s1")["travelers"]}
    for sid in UNSEEN_SCENARIO_IDS:
        scn = load_json(os.path.join(UNSEEN_DIR, f"{sid}.json"))
        traveler_names.update({t["id"]: t["name"] for t in scn["travelers"]})

    data = {
        "scenarios": scenarios,
        "evidence": evidence,
        "traveler_names": traveler_names,
        "destination_names": {
            code: info["name"] for code, info in world["rules"]["destinations"].items()
        },
    }

    template_path = os.path.join(HERE, "viewer_template.html")
    with open(template_path, encoding="utf-8") as f:
        template = f.read()

    data_json = json.dumps(data, ensure_ascii=False, indent=None)
    html = template.replace("/*__VIEWER_DATA__*/null", data_json)
    assert html != template, "the __VIEWER_DATA__ marker was not found in viewer_template.html"

    out_path = os.path.join(HERE, "viewer.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)

    total_events = sum(len(s["events"]) for s in scenarios) + (len(evidence["events"]) if evidence else 0)
    print(f"wrote {out_path} ({len(html)} bytes, {len(scenarios)} scenarios, {total_events} total trace events embedded)")


if __name__ == "__main__":
    main()
