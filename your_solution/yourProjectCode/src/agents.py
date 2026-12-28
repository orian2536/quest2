"""
Shared helpers for calling the 3 specialist agents (Itinerary, Budget,
Accessibility & Constraints). Each agent's system prompt is extracted
straight from its agent.md file in stage3-agents/, so that file stays the
single source of truth for what the agent is told - both stage3's
individual tests and stage4's orchestrator call the exact same prompts.
"""
import json
import os
import re

from llm import call_agent_json
from world import REPO_ROOT

STAGE3_DIR = os.path.join(REPO_ROOT, "your_solution", "stage3-agents")


def extract_prompt(agent_name):
    """Extracts just the '## הוראות לסוכן (הפרומפט)' section - stops at the
    next top-level heading (e.g. '## מה למדנו', a human-readable retro of
    past runs) instead of running to end-of-file, so that section is never
    accidentally sent to the LLM as part of its own system prompt."""
    agent_md_path = os.path.join(STAGE3_DIR, agent_name, "agent.md")
    text = open(agent_md_path, encoding="utf-8").read()
    m = re.search(r"## הוראות לסוכן \(הפרומפט\)\s*\n(.*?)(?:\n## |\Z)", text, re.S)
    if not m:
        raise RuntimeError(f"prompt section not found in {agent_md_path}")
    return m.group(1).strip()


ITINERARY_PROMPT = extract_prompt("itinerary-agent")
BUDGET_PROMPT = extract_prompt("budget-agent")
ACCESSIBILITY_PROMPT = extract_prompt("accessibility-agent")


def index_by_id(items):
    return {item["id"]: item for item in items}


def extract_relevant(world, itinerary):
    """Pulls out of the full data package only the records referenced by
    ids in the itinerary proposal - keeps budget/accessibility prompts
    small and focused, and surfaces any hallucinated id immediately."""
    t_idx = index_by_id(world["transport"])
    h_idx = index_by_id(world["hotels"])
    a_idx = index_by_id(world["activities"])

    transport_ids = [t.get("transport_id") for t in itinerary.get("transport", [])]
    hotel_ids = [l.get("hotel_id") for l in itinerary.get("lodging", [])]
    activity_ids = sorted({
        item.get("activity_id")
        for day in itinerary.get("days", [])
        for item in day.get("items", [])
    })

    missing = []

    def lookup(ids, idx):
        found = []
        for i in ids:
            if i in idx:
                found.append(idx[i])
            elif i is not None:
                missing.append(i)
        return found

    transport = lookup(transport_ids, t_idx)
    hotels = lookup(hotel_ids, h_idx)
    activities = lookup(activity_ids, a_idx)

    if missing:
        print(f"  !! WARNING: itinerary referenced unknown ids not in the data package: {missing}")

    return {"transport": transport, "hotels": hotels, "activities": activities}, missing


def call_itinerary(world, scenario, feedback=None, previous_proposal=None, allowed_destinations=None):
    parts = [
        "## התרחיש\n" + json.dumps(scenario, ensure_ascii=False),
        "## transport.json\n" + json.dumps(world["transport"], ensure_ascii=False),
        "## hotels.json\n" + json.dumps(world["hotels"], ensure_ascii=False),
        "## activities.json\n" + json.dumps(world["activities"], ensure_ascii=False),
    ]
    if allowed_destinations is not None:
        parts.append(
            "## יעדים אפשריים (בדיקה מקדימה, לפני כל הצעה)\n"
            "מתוך destinations_allowed בתרחיש, בדקנו מראש דרכונים, abroad_only ורצפת מחיר לכל יעד. "
            "רק היעדים הבאים עברו את הבדיקה המקדימה - הצע אך ורק אחד מהם: "
            + json.dumps(allowed_destinations, ensure_ascii=False)
        )
    if feedback:
        parts.append("## ההצעה הקודמת (נפסלה)\n" + json.dumps(previous_proposal, ensure_ascii=False))
        parts.append("## משוב עובדתי מסבב קודם - תקן את זה\n" + feedback)
        parts.append("החזר הצעת מסלול חדשה ומתוקנת, JSON בלבד.")
    else:
        parts.append("החזר הצעת מסלול אחת, JSON בלבד.")
    user_message = "\n\n".join(parts)
    return call_agent_json(ITINERARY_PROMPT, user_message)


def call_budget(world, scenario, itinerary):
    relevant, missing = extract_relevant(world, itinerary)
    budget_info = {
        "group_budget_ils": scenario["group_budget_ils"],
        "travelers": scenario["travelers"],
    }
    user_message = "\n\n".join([
        "## הצעת המסלול מסוכן המסלול\n" + json.dumps(itinerary, ensure_ascii=False),
        "## תקציב קבוצתי ומטיילים\n" + json.dumps(budget_info, ensure_ascii=False),
        "## הרשומות הרלוונטיות מחבילת הנתונים\n" + json.dumps(relevant, ensure_ascii=False),
        "## rules.json\n" + json.dumps(world["rules"], ensure_ascii=False),
        "חשב ובדוק, החזר JSON בלבד.",
    ])
    result, meta = call_agent_json(BUDGET_PROMPT, user_message)
    return result, meta, missing


def call_accessibility(world, scenario, itinerary):
    relevant, missing = extract_relevant(world, itinerary)
    relevant.pop("transport", None)
    user_message = "\n\n".join([
        "## הצעת המסלול מסוכן המסלול\n" + json.dumps(itinerary, ensure_ascii=False),
        "## מטיילים\n" + json.dumps(scenario["travelers"], ensure_ascii=False),
        "## תאריכי הטיול\n" + json.dumps(scenario["trip"], ensure_ascii=False),
        "## הרשומות הרלוונטיות מחבילת הנתונים\n" + json.dumps(relevant, ensure_ascii=False),
        "## rules.json\n" + json.dumps(world["rules"], ensure_ascii=False),
        "בדוק, החזר JSON בלבד.",
    ])
    result, meta = call_agent_json(ACCESSIBILITY_PROMPT, user_message)
    return result, meta, missing
