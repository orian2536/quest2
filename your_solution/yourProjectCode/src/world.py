"""Loads the trip-planning world (scenarios + data) from instructions_and_data/."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DATA_DIR = os.path.join(REPO_ROOT, "instructions_and_data", "data")
SCENARIOS_DIR = os.path.join(REPO_ROOT, "instructions_and_data", "scenarios")
OUTPUT_FORMAT_DIR = os.path.join(REPO_ROOT, "instructions_and_data", "output-format")
OUTPUTS_DIR = os.path.join(REPO_ROOT, "your_solution", "outputs")


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_world():
    return {
        "rules": _load(os.path.join(DATA_DIR, "rules.json")),
        "transport": _load(os.path.join(DATA_DIR, "transport.json")),
        "hotels": _load(os.path.join(DATA_DIR, "hotels.json")),
        "activities": _load(os.path.join(DATA_DIR, "activities.json")),
    }


def load_scenario(scenario_id):
    return _load(os.path.join(SCENARIOS_DIR, f"{scenario_id}.json"))


def load_schema():
    return _load(os.path.join(OUTPUT_FORMAT_DIR, "trip_plan.schema.json"))


def world_as_text(world):
    """The whole world, dumped as compact JSON blocks, for embedding in a prompt."""
    parts = []
    for key in ("rules", "transport", "hotels", "activities"):
        parts.append(f"### {key}.json\n{json.dumps(world[key], ensure_ascii=False, indent=None)}")
    return "\n\n".join(parts)
