"""
Unit tests for stage4_travel_agent.describe_alternative()'s "budget" relax
phrasing - pure data-in/data-out (world + a plain scenario dict + a plain
alt dict), no agent/LLM calls. The question must quote whatever THIS
alternative's own per-traveler cost (alt["budget"]["per_traveler"], as
checks.py computed it for the real built itinerary) actually is - not
floor.py's generic best-case floor for the destination, which can differ
whenever the real room/transport assignment isn't the theoretical
cheapest one.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from world import load_world
import stage4_travel_agent as S

# A minimal made-up scenario (describe_alternative only reads travelers'
# personal_budget_ils and group_budget_ils for the "budget" relax key) -
# same shape as x2 (your_solution/yourProjectCode/unseen_tests/x2.json),
# not one of s1-s4.
SCENARIO = {
    "scenario_id": "test-describe-alt",
    "group_budget_ils": 40000,
    "travelers": [
        {"id": "maya", "name": "מאיה", "personal_budget_ils": None},
        {"id": "tal", "name": "טל", "personal_budget_ils": 1800},
    ],
}


def _alt(total, per_traveler):
    return {"destination": "ATH", "relaxes": ["budget"], "budget": {"total": total, "per_traveler": per_traveler}}


class DescribeAlternativeBudgetPhrasingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = load_world()

    def test_uses_the_alternatives_own_actual_cost_not_floors_best_case(self):
        """floor.py's best-case for Tal at ATH is 2025 (see
        test_floor.py's PersonalBudgetCapTests) - this alt's ACTUAL built
        itinerary costs him 2500 instead (a different, non-best-case room
        assignment). The question must quote 2500, not 2025."""
        alt = _alt(total=15000, per_traveler={"maya": 3000, "tal": 2500})
        text = S.describe_alternative(self.world, SCENARIO, alt)
        self.assertIn("2500", text)
        self.assertNotIn("2025", text)
        self.assertIn("טל", text)

    def test_mentions_both_reasons_when_group_and_personal_are_both_exceeded(self):
        alt = _alt(total=45000, per_traveler={"maya": 3000, "tal": 2200})
        text = S.describe_alternative(self.world, SCENARIO, alt)
        self.assertIn("טל", text)
        self.assertIn("2200", text)
        self.assertIn("45000", text)

    def test_falls_back_to_group_budget_wording_when_no_personal_cap_is_exceeded(self):
        """Mirrors s4's real LON alternative: only the group total is over
        budget: every traveler's own actual cost stays under their cap."""
        alt = _alt(total=45000, per_traveler={"maya": 20000, "tal": 1500})
        text = S.describe_alternative(self.world, SCENARIO, alt)
        self.assertIn("תקציב הקבוצתי", text)
        self.assertIn("45000", text)
        self.assertNotIn("תקרה", text)


if __name__ == "__main__":
    unittest.main()
