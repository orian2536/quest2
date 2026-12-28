"""
Unit tests for checks.py - pure Python, no LLM call. One fault per test:
each test starts from a hand-built, known-clean itinerary (real ids from
transport.json/hotels.json/activities.json, not invented ones) and mutates
exactly one thing, then asserts checks.evaluate() reports a violation whose
text contains the expected rule tag ("steps:", "dietary:", "passport:", ...).
"""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from world import load_world, load_scenario
import checks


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
}

CLEAN_ACCESS_RESULT = {"decision": "approve", "violations": [], "unmet_wishes": [], "required_documents": []}


def clean():
    return copy.deepcopy(CLEAN_ETH_ITINERARY), copy.deepcopy(CLEAN_ACCESS_RESULT)


def any_violation_has(violations, needle):
    return any(needle in v for v in violations)


class ChecksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = load_world()
        cls.s2 = load_scenario("s2")

    def test_clean_itinerary_has_no_violations(self):
        itinerary, access_result = clean()
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertEqual(hard["violations"], [])

    def test_unknown_transport_id_is_a_violation(self):
        itinerary, access_result = clean()
        itinerary["transport"][0]["transport_id"] = "T-FAKE-999"
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "transport:"))

    def test_unknown_hotel_id_is_a_violation(self):
        itinerary, access_result = clean()
        itinerary["lodging"][0]["hotel_id"] = "H-FAKE-999"
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "lodging:"))

    def test_unknown_activity_id_is_a_grounding_violation(self):
        itinerary, access_result = clean()
        itinerary["days"][0]["items"][0]["activity_id"] = "A-FAKE-999"
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "grounding:"))

    def test_steps_violation_for_dana(self):
        """Dana has max_steps=10. Moving her into H-ETH-3 (24 steps) must
        be caught even though nothing else about the plan changed."""
        itinerary, access_result = clean()
        itinerary["lodging"][0]["hotel_id"] = "H-ETH-3"
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "steps:"))

    def test_dietary_violation_for_itai(self):
        """Itai is vegetarian. Adding him to A-ETH-05 (vegetarian_ok=false)
        must be caught."""
        itinerary, access_result = clean()
        itinerary["days"][0]["items"].append({
            "activity_id": "A-ETH-05", "start": "12:00", "end": "13:30",
            "traveler_ids": ["itai"],
        })
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "dietary:"))

    def test_activity_hours_violation(self):
        """A-ETH-06 closes at 22:00 - scheduling it at 23:00 must be caught."""
        itinerary, access_result = clean()
        itinerary["days"][0]["items"][0]["start"] = "23:00"
        itinerary["days"][0]["items"][0]["end"] = "23:30"
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "activity:"))

    def test_activity_overlap_violation(self):
        itinerary, access_result = clean()
        itinerary["days"][0]["items"].append({
            "activity_id": "A-ETH-04", "start": "13:00", "end": "15:00",
            "traveler_ids": ["noa"],
        })
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "overlap:"))

    def test_fixed_start_time_violation_for_jeep_tour(self):
        """A-ETH-02's notes say it departs once a day, at 08:00 - starting
        it at 10:00 is within open/close (08:00-17:00) and the 300-minute
        duration still fits, so only the fixed-start rule catches this."""
        itinerary, access_result = clean()
        itinerary["days"][0]["items"].append({
            "activity_id": "A-ETH-02", "start": "10:00", "end": "15:00",
            "traveler_ids": ["noa"],
        })
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "fixed_start:"))

    def test_group_budget_violation(self):
        itinerary, access_result = clean()
        scenario = dict(self.s2, group_budget_ils=100)
        hard = checks.evaluate(self.world, scenario, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "budget:"))

    def test_personal_budget_violation_for_ran(self):
        itinerary, access_result = clean()
        scenario = copy.deepcopy(self.s2)
        for t in scenario["travelers"]:
            if t["id"] == "ran":
                t["personal_budget_ils"] = 10
        hard = checks.evaluate(self.world, scenario, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "budget:"))

    def test_everyone_travels_violation_when_someone_is_missing(self):
        itinerary, access_result = clean()
        itinerary["traveler_ids"] = ["noa", "dana", "itai", "ran"]
        itinerary["lodging"][1]["rooms"] = [{"room_type": "single", "traveler_ids": ["itai"]},
                                              {"room_type": "single", "traveler_ids": ["ran"]}]
        for tr in itinerary["transport"]:
            tr["traveler_ids"] = ["noa", "dana", "itai", "ran"]
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "everyone_travels:"))

    def test_relax_budget_suppresses_the_budget_violation(self):
        """Proves the relax mechanism actually works, not just ignored:
        the same over-budget scenario as test_group_budget_violation, but
        with relax={"budget"} - must come back clean."""
        itinerary, access_result = clean()
        scenario = dict(self.s2, group_budget_ils=100)
        hard = checks.evaluate(self.world, scenario, itinerary, access_result, relax={"budget"})
        self.assertFalse(any_violation_has(hard["violations"], "budget:"))

    def test_missing_document_for_london(self):
        itinerary = {
            "destination": "LON",
            "traveler_ids": ["noa", "dana", "itai", "ran", "yael"],
            "transport": [
                {"transport_id": "T-LON-F1", "date": "2027-03-11", "traveler_ids": ["noa", "dana", "itai", "ran", "yael"]},
                {"transport_id": "T-LON-R1", "date": "2027-03-15", "traveler_ids": ["noa", "dana", "itai", "ran", "yael"]},
            ],
            "lodging": [
                {"hotel_id": "H-LON-3", "check_in": "2027-03-11", "check_out": "2027-03-15",
                 "rooms": [{"room_type": "double", "traveler_ids": ["noa", "dana"]},
                            {"room_type": "double", "traveler_ids": ["itai", "ran"]},
                            {"room_type": "single", "traveler_ids": ["yael"]}]},
            ],
            "days": [],
        }
        access_result = {"decision": "approve", "violations": [], "unmet_wishes": [], "required_documents": []}
        hard = checks.evaluate(self.world, self.s2, itinerary, access_result)
        self.assertTrue(any_violation_has(hard["violations"], "documents:"))


if __name__ == "__main__":
    unittest.main()
