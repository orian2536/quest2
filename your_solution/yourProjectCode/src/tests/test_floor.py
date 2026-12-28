"""
Unit tests for floor.py - pure Python, no LLM call, no network. One fault
(or one fact) per test. The exact floor numbers below (6240 / 11205 /
21305) were cross-checked two ways: by hand against
transport.json/hotels.json/rules.json, and by building the exact lodging
plan floor.py picks and running it through the official
selfValidationTool/validate.py's own compute() directly (Eilat comes back
with zero violations at 6240; Athens comes back with exactly one violation
- Yael's passport - at 11205). They are pinned here, not in any product
code, so a change to the real pricing data or to the floor formula shows
up as a failing test instead of silently drifting.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from world import load_world, load_scenario
import floor


class FloorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = load_world()
        cls.s1 = load_scenario("s1")
        cls.s4 = load_scenario("s4")

    def test_eth_floor_is_6240(self):
        """Eilat: cheapest bus (120 pp each way) + the cheapest lodging
        split over ALL ways to divide the group into rooms, each room at
        any hotel - Dana (max_steps=10) alone in a single at H-ETH-2
        (2000), the other 4 (no steps limit) in two doubles at the
        cheapest hotel overall, H-ETH-3 (3040). Housing everyone at one
        shared hotel would cost more (8800) - the group does not have to
        share a hotel, so that is not the floor."""
        total, breakdown, reason = floor.price_floor(self.world, self.s1, "ETH", self.s1["travelers"])
        self.assertIsNone(reason)
        self.assertEqual(total, 6240)
        hotels_used = {room["hotel_id"] for room in breakdown["lodging_plan"]}
        self.assertEqual(hotels_used, {"H-ETH-2", "H-ETH-3"})

    def test_ath_floor_is_11205(self):
        """Athens: same split pattern as Eilat - Dana alone in a single at
        H-ATH-2 (the only hotel that fits her max_steps=10), the other 4 in
        two doubles at the cheapest hotel overall, H-ATH-3."""
        total, breakdown, reason = floor.price_floor(self.world, self.s1, "ATH", self.s1["travelers"])
        self.assertIsNone(reason)
        self.assertEqual(total, 11205)
        hotels_used = {room["hotel_id"] for room in breakdown["lodging_plan"]}
        self.assertEqual(hotels_used, {"H-ATH-2", "H-ATH-3"})

    def test_lon_floor_is_21305(self):
        """London: the cheapest hotel overall (H-LON-3) also happens to fit
        Dana's max_steps=10, so splitting the group across hotels can't
        beat packing everyone into H-LON-3 - this is the one destination
        where PLAN.md's own worked example number happens to match."""
        total, breakdown, reason = floor.price_floor(self.world, self.s1, "LON", self.s1["travelers"])
        self.assertIsNone(reason)
        self.assertEqual(total, 21305)
        hotels_used = {room["hotel_id"] for room in breakdown["lodging_plan"]}
        self.assertEqual(hotels_used, {"H-LON-3"})

    def test_abroad_only_blocks_eth(self):
        """s4 has abroad_only=true - ETH must be hard-blocked regardless of
        its (otherwise fine) price floor."""
        reason = floor.hard_block(self.world, self.s4, "ETH", self.s4["travelers"], relax=frozenset())
        self.assertIsNotNone(reason)

    def test_yael_passport_blocks_athens(self):
        """Yael's passport (expires 2027-05-20) doesn't meet Greece's
        schengen rule (valid >=3 months after a 2027-03-11 departure) -
        Athens must be blocked regardless of budget."""
        reason = floor.hard_block(self.world, self.s4, "ATH", self.s4["travelers"], relax=frozenset())
        self.assertIsNotNone(reason)
        self.assertIn("יעל", reason)

    def test_yael_passport_is_fine_for_london(self):
        """London only requires the passport to be valid through the end of
        the stay (2027-03-11) - Yael's passport (expires 2027-05-20) is
        fine there, so London must NOT be hard-blocked by passport."""
        reason = floor.hard_block(self.world, self.s4, "LON", self.s4["travelers"], relax=frozenset())
        self.assertIsNone(reason)

    def test_s4_all_three_destinations_blocked(self):
        """The actual proof behind s4's infeasible result: ETH blocked by
        abroad_only, ATH blocked by Yael's passport, LON's floor (21305)
        exceeds the 17000 group budget - every allowed destination is
        blocked, by three different mechanisms."""
        assessment = floor.assess_destinations(self.world, self.s4)
        self.assertEqual(len(assessment), 3)
        for a in assessment:
            self.assertFalse(a["possible"], f'{a["destination"]} should be blocked: {a}')

    def test_relaxing_abroad_only_unblocks_eth_for_s4(self):
        assessment = floor.assess_destinations(self.world, self.s4, relax={"abroad_only"})
        eth = next(a for a in assessment if a["destination"] == "ETH")
        self.assertTrue(eth["possible"])

    def test_relaxing_budget_unblocks_london_for_s4(self):
        assessment = floor.assess_destinations(self.world, self.s4, relax={"budget"})
        lon = next(a for a in assessment if a["destination"] == "LON")
        self.assertTrue(lon["possible"])

    def test_find_relax_options_covers_at_least_two_keys_for_s4(self):
        options = floor.find_relax_options(self.world, self.s4)
        keys = {o["relax_key"] for o in options}
        self.assertGreaterEqual(len(keys), 2, options)


def _plan_from_floor(scenario, destination, travelers, breakdown, outbound_id, return_id):
    """Builds a minimal (no days/activities) trip_plan from floor.py's own
    price_floor() breakdown, so this stays in sync with the algorithm
    automatically instead of hardcoding a room layout."""
    start, end = scenario["trip"]["start_date"], scenario["trip"]["end_date"]
    all_ids = [t["id"] for t in travelers]
    return {
        "scenario_id": scenario["scenario_id"], "status": "feasible", "destination": destination,
        "traveler_ids": all_ids,
        "transport": [
            {"transport_id": outbound_id, "date": start, "traveler_ids": all_ids},
            {"transport_id": return_id, "date": end, "traveler_ids": all_ids},
        ],
        "lodging": [
            {"hotel_id": room["hotel_id"], "check_in": start, "check_out": end,
             "rooms": [{"room_type": room["room_type"], "traveler_ids": room["traveler_ids"]}]}
            for room in breakdown["lodging_plan"]
        ],
        "days": [], "documents": [],
    }


class FloorAgainstOfficialValidatorTests(unittest.TestCase):
    """Self-verification the user asked for explicitly: build the exact
    plan floor.py's cheapest lodging split produces, and run it through the
    OFFICIAL selfValidationTool/validate.py's own compute() - not our own
    checks.py, which could share a bug with floor.py. Eilat must come back
    completely clean; Athens must come back with exactly the passport
    violation (and nothing else - proving the room split itself is valid)."""

    @classmethod
    def setUpClass(cls):
        from world import REPO_ROOT, DATA_DIR
        sys.path.insert(0, os.path.join(REPO_ROOT, "instructions_and_data", "selfValidationTool"))
        import validate
        cls.validate = validate
        cls.world = load_world()
        cls.official_world = validate.World(DATA_DIR)
        cls.s1 = load_scenario("s1")

    def _run(self, destination, outbound_id, return_id):
        total, breakdown, reason = floor.price_floor(self.world, self.s1, destination, self.s1["travelers"])
        self.assertIsNone(reason)
        plan = _plan_from_floor(self.s1, destination, self.s1["travelers"], breakdown, outbound_id, return_id)
        fails = []
        computed_total, _ = self.validate.compute(self.official_world, self.s1, plan, fails)
        plan["budget"] = {"total": computed_total}
        fails = []
        self.validate.compute(self.official_world, self.s1, plan, fails)
        self.assertEqual(round(computed_total), total)
        return fails

    def test_eilat_floor_plan_is_fully_clean(self):
        fails = self._run("ETH", "T-ETH-B1", "T-ETH-B2")
        self.assertEqual(fails, [])

    def test_athens_floor_plan_has_only_the_passport_violation(self):
        fails = self._run("ATH", "T-ATH-F1", "T-ATH-R1")
        self.assertEqual(len(fails), 1, fails)
        self.assertTrue(fails[0].startswith("passport:"), fails)
        self.assertIn("יעל", fails[0])


if __name__ == "__main__":
    unittest.main()
