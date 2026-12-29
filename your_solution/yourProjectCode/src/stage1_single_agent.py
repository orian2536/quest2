"""
Stage 1: a single, naive agent that gets a scenario + the whole travel world
and must return one full trip_plan in one shot, with no role split and no
veto/revise loop. We deliberately do NOT improve it - the point is to see
where it breaks, as evidence for the stage-2 team design.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm import call_agent  # noqa: E402
from world import load_scenario, load_schema, load_world, world_as_text, REPO_ROOT  # noqa: E402

PROMPT_MD = os.path.join(REPO_ROOT, "your_solution", "stage1-single-agent", "prompt.md")
OUT_DIR = os.path.join(REPO_ROOT, "your_solution", "stage1-single-agent", "raw-runs")
EXAMPLE_PLAN = os.path.join(
    REPO_ROOT, "instructions_and_data", "output-format", "example_trip_plan.json"
)


def extract_agent_prompt(prompt_md_path):
    """Returns ONLY the agent's actual prompt text - stops at the next `##`
    heading, whatever it is, so an explanatory paragraph placed right after
    the prompt (e.g. notes on how the prompt was built) is never swept into
    the capture just because no one has written a heading for it yet."""
    text = open(prompt_md_path, encoding="utf-8").read()
    m = re.search(
        r"## הפרומפט המלא של הסוכן\s*\n(.*?)\n## ",
        text,
        re.S,
    )
    if not m:
        raise RuntimeError("Could not find the agent prompt section in prompt.md")
    return m.group(1).strip()


def run_one(scenario_id, agent_prompt, schema, example, world, model=None, out_stem=None):
    """out_stem names the output files (defaults to scenario_id); never
    overwrites an existing raw/plan file, so repeat runs for the same
    scenario each get their own evidence instead of destroying the last
    one's."""
    scenario = load_scenario(scenario_id)
    out_stem = out_stem or scenario_id
    user_message = (
        f"## סכמת הפלט הנדרשת (trip_plan.schema.json)\n{json.dumps(schema, ensure_ascii=False)}\n\n"
        f"## דוגמה לפלט בפורמט הנכון (תרחיש אחר, רק לצורת ההחזרה)\n{json.dumps(example, ensure_ascii=False)}\n\n"
        f"## עולם הנסיעות (כל הנתונים הזמינים - טיסות, מלונות, פעילויות, חוקים)\n{world_as_text(world)}\n\n"
        f"## התרחיש\n{json.dumps(scenario, ensure_ascii=False, indent=2)}\n\n"
        "החזר trip_plan אחד לתרחיש הזה, JSON בלבד."
    )
    call_kwargs = {"model": model} if model else {}
    os.makedirs(OUT_DIR, exist_ok=True)
    raw_path = os.path.join(OUT_DIR, f"{out_stem}_raw.txt")
    if os.path.exists(raw_path):
        print(f"[{scenario_id}] skipped, saved run already exists: {raw_path} (move it to run again)")
        return
    result_text, meta = call_agent(agent_prompt, user_message, **call_kwargs)
    with open(raw_path, "w", encoding="utf-8") as f:
        f.write(result_text)
    print(f"[{scenario_id}] cost=${meta['cost_usd']:.4f} -> {raw_path}")
    try:
        text = result_text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1]
            if text.endswith("```"):
                text = text.rsplit("```", 1)[0]
        plan = json.loads(text)
        json_path = os.path.join(OUT_DIR, f"{out_stem}_plan.json")
        if os.path.exists(json_path):
            raise RuntimeError(f"refusing to overwrite existing file: {json_path}")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
        print(f"  parsed OK -> {json_path}")
    except json.JSONDecodeError as ex:
        print(f"  !! did not return valid JSON: {ex}")


def main():
    agent_prompt = extract_agent_prompt(PROMPT_MD)
    schema = load_schema()
    world = load_world()
    with open(EXAMPLE_PLAN, encoding="utf-8") as f:
        example = json.load(f)
    for scenario_id in ("s2", "s3"):
        run_one(scenario_id, agent_prompt, schema, example, world)


if __name__ == "__main__":
    main()
