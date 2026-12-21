"""
Stage 3: builds + individually tests each of the 3 specialist agents
(Itinerary, Budget, Accessibility & Constraints), by calling the real
`claude` CLI for each one (via agents.py / llm.py).

Run order: itinerary-agent proposes a trip on scenario s3, then that real
proposal is fed to budget-agent and accessibility-agent individually -
mirroring how the Travel Agent orchestrator calls them in stage 4.
"""
import json
import os

from agents import STAGE3_DIR, call_itinerary, call_budget, call_accessibility, extract_relevant
from world import load_world, load_scenario


def save_io(agent_name, test_input, test_output):
    agent_dir = os.path.join(STAGE3_DIR, agent_name)
    with open(os.path.join(agent_dir, "test_input.json"), "w", encoding="utf-8") as f:
        json.dump(test_input, f, ensure_ascii=False, indent=2)
    with open(os.path.join(agent_dir, "test_output.json"), "w", encoding="utf-8") as f:
        json.dump(test_output, f, ensure_ascii=False, indent=2)


def main():
    world = load_world()
    scenario = load_scenario("s3")

    itinerary, meta = call_itinerary(world, scenario)
    print(f"[itinerary-agent] cost=${meta['cost_usd']:.4f}")
    save_io("itinerary-agent", {
        "scenario": scenario,
        "transport": world["transport"],
        "hotels": world["hotels"],
        "activities": world["activities"],
    }, itinerary)

    budget_result, meta, _ = call_budget(world, scenario, itinerary)
    print(f"[budget-agent] cost=${meta['cost_usd']:.4f}")
    relevant, _ = extract_relevant(world, itinerary)
    save_io("budget-agent", {
        "proposal": itinerary,
        "group_budget_ils": scenario["group_budget_ils"],
        "travelers": scenario["travelers"],
        **relevant,
        "rules": world["rules"],
    }, budget_result)

    access_result, meta, _ = call_accessibility(world, scenario, itinerary)
    print(f"[accessibility-agent] cost=${meta['cost_usd']:.4f}")
    relevant, _ = extract_relevant(world, itinerary)
    relevant.pop("transport", None)
    save_io("accessibility-agent", {
        "proposal": itinerary,
        "travelers": scenario["travelers"],
        "trip": scenario["trip"],
        **relevant,
        "rules": world["rules"],
    }, access_result)


if __name__ == "__main__":
    main()
