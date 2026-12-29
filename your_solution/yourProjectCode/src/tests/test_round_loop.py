"""
TESTS WITH MOCKED MODEL RESPONSES - no real LLM call, no network, no cost.

These exercise stage4_travel_agent.py's OWN round-loop logic (propose/veto/
revise, checks.py overriding agent approval, escalation on round
exhaustion), not the real itinerary/budget/accessibility agents: each test
replaces stage4_travel_agent.call_itinerary/call_budget/call_accessibility
with a canned, clearly-fake sequence of responses (built below, not pulled
from any real run). floor.py and checks.py themselves run for real on real
data (scenario s2) - that is exactly the trust boundary this round loop
exists to enforce, so faking those too would test nothing.
"""
import copy
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from world import load_world, load_scenario
import stage4_travel_agent as S

# A known-clean ETH itinerary for scenario s2 (same real ids as
# tests/test_checks.py's CLEAN_ETH_ITINERARY) - FAKE/MOCK data for this
# test file, not a real agent response.
CLEAN_ETH_ITINERARY = {
    "destination": "ETH",
    "traveler_ids": ["noa", "dana", "itai", "ran", "yael"],
    "transport": [
        {"transport_id": "T-ETH-F1", "date": "2027-03-11", "traveler_ids": ["noa", "dana", "itai", "ran", "yael"]},
        {"transport_id": "T-ETH-R2", "date": "2027-03-15", "traveler_ids": ["noa", "dana", "itai", "ran", "yael"]},
    ],
    "lodging": [
        {"hotel_id": "H-ETH-1", "check_in": "2027-03-11", "check_out": "2027-03-15",
         "rooms": [{"room_type": "double", "traveler_ids": ["noa", "dana"]}]},
        {"hotel_id": "H-ETH-2", "check_in": "2027-03-11", "check_out": "2027-03-15",
         "rooms": [{"room_type": "double", "traveler_ids": ["itai", "ran"]},
                    {"room_type": "single", "traveler_ids": ["yael"]}]},
    ],
    "days": [
        {"date": "2027-03-11", "items": [
            {"activity_id": "A-ETH-06", "start": "12:30", "end": "14:00",
             "traveler_ids": ["noa", "dana", "itai", "ran", "yael"]},
        ]},
    ],
    "notes_for_other_agents": "MOCK - test fixture, not a real agent response.",
}

# MOCK budget-agent / accessibility-agent responses, not real ones.
MOCK_APPROVE_BUDGET = {"decision": "approve", "veto_reason": None, "computed_total_ils": 12345,
                        "by_category_ils": []}
MOCK_APPROVE_ACCESS = {"decision": "approve", "violations": [], "unmet_wishes": [], "required_documents": []}


def clean_itinerary():
    return copy.deepcopy(CLEAN_ETH_ITINERARY)


class RoundLoopMockedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = load_world()
        cls.s2 = load_scenario("s2")

    def test_a_flawed_proposal_is_vetoed_then_revised_then_approved(self):
        """Round 1's MOCK itinerary hallucinates a hotel id that does not
        exist in hotels.json - the orchestrator's own proposal_grounded()
        check must veto it WITHOUT ever calling budget/accessibility. Round
        2's MOCK itinerary is the clean fixture - must be approved."""
        flawed = clean_itinerary()
        flawed["lodging"][0]["hotel_id"] = "H-FAKE-DOES-NOT-EXIST"
        fixed = clean_itinerary()

        with patch.object(S, "call_itinerary", side_effect=[(flawed, {}), (fixed, {})]) as mock_it, \
             patch.object(S, "call_budget", return_value=(copy.deepcopy(MOCK_APPROVE_BUDGET), {}, [])) as mock_bu, \
             patch.object(S, "call_accessibility", return_value=(copy.deepcopy(MOCK_APPROVE_ACCESS), {}, [])) as mock_ac:
            plan, trace = S.run_scenario(self.world, self.s2)

        self.assertEqual(plan["status"], "feasible")
        self.assertEqual(mock_it.call_count, 2)
        # round 1's hallucinated id must be caught before spending a
        # budget/accessibility call on it - exactly one real call each,
        # both from round 2.
        self.assertEqual(mock_bu.call_count, 1)
        self.assertEqual(mock_ac.call_count, 1)
        actions = [(e["agent"], e["action"], e["round"]) for e in trace]
        self.assertIn(("travel_agent", "veto", 1), actions)
        self.assertIn(("itinerary", "revise", 2), actions)
        self.assertIn(("travel_agent", "approve", 2), actions)

    def _agent_only_veto(self, budget_results, access_results):
        """Both rounds use the clean fixture, so the real checks.py finds
        nothing: only the MOCK agent's veto can send round 1 back."""
        with patch.object(S, "call_itinerary", side_effect=[(clean_itinerary(), {}), (clean_itinerary(), {})]) as mock_it, \
             patch.object(S, "call_budget", side_effect=[(r, {}, []) for r in budget_results]), \
             patch.object(S, "call_accessibility", side_effect=[(r, {}, []) for r in access_results]):
            plan, trace = S.run_scenario(self.world, self.s2)
        self.assertEqual(mock_it.call_count, 2)
        actions = [(e["agent"], e["action"], e["round"]) for e in trace]
        self.assertNotIn(("travel_agent", "approve", 1), actions)
        self.assertIn(("travel_agent", "revise", 1), actions)
        self.assertIn(("travel_agent", "approve", 2), actions)
        self.assertEqual(plan["status"], "feasible")
        return mock_it.call_args_list[1].kwargs["feedback"], plan

    def test_budget_agent_veto_is_binding_even_when_checks_py_is_clean(self):
        veto = dict(copy.deepcopy(MOCK_APPROVE_BUDGET), decision="veto", veto_reason="MOCK budget veto")
        feedback, plan = self._agent_only_veto(
            [veto, copy.deepcopy(MOCK_APPROVE_BUDGET)],
            [copy.deepcopy(MOCK_APPROVE_ACCESS), copy.deepcopy(MOCK_APPROVE_ACCESS)])
        self.assertIn("MOCK budget veto", feedback)
        self.assertTrue(any("MOCK budget veto" in t["reason"] for t in plan["tradeoffs"]))

    def test_accessibility_agent_veto_is_binding_even_when_checks_py_is_clean(self):
        veto = dict(copy.deepcopy(MOCK_APPROVE_ACCESS), decision="veto",
                    violations=[{"traveler_id": "dana", "detail": "MOCK access veto"}])
        feedback, _ = self._agent_only_veto(
            [copy.deepcopy(MOCK_APPROVE_BUDGET), copy.deepcopy(MOCK_APPROVE_BUDGET)],
            [veto, copy.deepcopy(MOCK_APPROVE_ACCESS)])
        self.assertIn("MOCK access veto", feedback)

    def test_b_checks_py_vetoes_even_when_both_mock_agents_approve(self):
        """Round 1's MOCK itinerary puts Dana (max_steps=10) in H-ETH-3 (24
        steps) - a real steps violation - but the MOCK accessibility agent
        wrongly says 'approve' anyway (exactly the kind of agent miss
        stage1-single-agent/failure-log.md documents for real runs).
        checks.py is real (not mocked) and must veto regardless of what
        the mocked agents said. Round 2's MOCK itinerary fixes the hotel -
        must be approved."""
        flawed = clean_itinerary()
        flawed["lodging"][0]["hotel_id"] = "H-ETH-3"
        fixed = clean_itinerary()

        with patch.object(S, "call_itinerary", side_effect=[(flawed, {}), (fixed, {})]), \
             patch.object(S, "call_budget", return_value=(copy.deepcopy(MOCK_APPROVE_BUDGET), {}, [])), \
             patch.object(S, "call_accessibility", return_value=(copy.deepcopy(MOCK_APPROVE_ACCESS), {}, [])):
            plan, trace = S.run_scenario(self.world, self.s2)

        self.assertEqual(plan["status"], "feasible")
        round1_vetoes = [e for e in trace if e["round"] == 1 and e["agent"] == "travel_agent" and e["action"] == "veto"]
        self.assertTrue(round1_vetoes, "expected a travel_agent veto in round 1 despite both mock agents approving")
        self.assertTrue(any("steps:" in e["summary"] for e in round1_vetoes),
                         f"expected a steps: violation in the round-1 veto, got: {round1_vetoes}")

    def test_c_three_failed_rounds_on_a_possible_destination_escalates_not_infeasible(self):
        """All 3 rounds' MOCK itineraries repeat the same broken lodging
        (Dana in H-ETH-3), with the MOCK accessibility agent always saying
        'approve' - so only checks.py ever catches it, every round. ETH is
        genuinely possible per floor.py on s2's real data, so after 3
        rounds this must raise NeedsEscalation with a real question -
        never a trip_plan claiming infeasible, which would be dishonest
        (a solvable destination exists, the mocked team just never fixed
        it)."""
        flawed = clean_itinerary()
        flawed["lodging"][0]["hotel_id"] = "H-ETH-3"

        with patch.object(S, "call_itinerary", side_effect=[(copy.deepcopy(flawed), {}) for _ in range(3)]), \
             patch.object(S, "call_budget", return_value=(copy.deepcopy(MOCK_APPROVE_BUDGET), {}, [])), \
             patch.object(S, "call_accessibility", return_value=(copy.deepcopy(MOCK_APPROVE_ACCESS), {}, [])):
            with self.assertRaises(S.NeedsEscalation) as ctx:
                S.run_scenario(self.world, self.s2)

        exc = ctx.exception
        self.assertIn("ETH", exc.possible_destinations)
        self.assertTrue(exc.question.strip(), "NeedsEscalation must carry a real question_for_human")
        self.assertTrue(any(e["agent"] == "travel_agent" and e["action"] == "escalate" for e in exc.trace),
                         "the trace must include an escalate event even though no trip_plan is written")


if __name__ == "__main__":
    unittest.main()
