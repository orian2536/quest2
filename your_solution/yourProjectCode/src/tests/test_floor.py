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
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from world import REPO_ROOT, load_world, load_scenario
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


class PersonalBudgetCapTests(unittest.TestCase):
    """x2 is an unseen test scenario (your_solution/yourProjectCode/unseen_tests/x2.json,
    not one of s1-s4) with a generous group budget (40000) but one traveler,
    Tal, whose personal_budget_ils (1800) is too low to ever be met at ATH
    or LON, even with zero activities in the cheapest possible room split -
    the gap that was found when x2 was first run and that this fix closes.
    The exact floor numbers (2025 at ATH, 4165 at LON, the latter including
    the UK ETA document fee) were confirmed by hand against
    transport.json/hotels.json/rules.json before this fix was written."""

    @classmethod
    def setUpClass(cls):
        cls.world = load_world()
        x2_path = os.path.join(REPO_ROOT, "your_solution", "yourProjectCode",
                                "unseen_tests", "x2.json")
        with open(x2_path, encoding="utf-8") as f:
            cls.x2 = json.load(f)

    def test_x2_tal_blocks_athens_at_2025_vs_1800(self):
        total, breakdown, reason = floor.price_floor(self.world, self.x2, "ATH", self.x2["travelers"])
        self.assertIsNone(total)
        self.assertIsNotNone(reason)
        self.assertIn("טל", reason)
        self.assertIn("2025", reason)
        self.assertIn("1800", reason)
        # x2's group budget (40000) is nowhere near exceeded at ATH - only
        # Tal's personal cap is the problem, so the reason must stay
        # single, not grow a spurious "group budget" clause too.
        self.assertNotIn("התקציב הקבוצתי לא ניתן", reason)
        blockers = floor.personal_budget_blocking_travelers(self.world, self.x2, "ATH")
        self.assertEqual(blockers, [("tal", "טל", 2025, 1800)])

    def test_x2_tal_blocks_london_at_4165_vs_1800(self):
        total, breakdown, reason = floor.price_floor(self.world, self.x2, "LON", self.x2["travelers"])
        self.assertIsNone(total)
        self.assertIsNotNone(reason)
        self.assertIn("טל", reason)
        self.assertIn("4165", reason)
        self.assertIn("1800", reason)
        self.assertNotIn("התקציב הקבוצתי לא ניתן", reason)
        blockers = floor.personal_budget_blocking_travelers(self.world, self.x2, "LON")
        self.assertEqual(blockers, [("tal", "טל", 4165, 1800)])

    def test_x2_all_three_destinations_blocked(self):
        """ETH is blocked by abroad_only, ATH/LON by Tal's personal cap -
        every allowed destination ruled out before any proposal, exactly
        the all-blocked condition that makes x2 a `status: infeasible`
        case from the start (never reaches the propose/veto loop)."""
        assessment = floor.assess_destinations(self.world, self.x2)
        self.assertEqual(len(assessment), 3)
        for a in assessment:
            self.assertFalse(a["possible"], f'{a["destination"]} should be blocked: {a}')

    def test_relaxing_budget_unblocks_athens_and_london_for_x2(self):
        assessment = floor.assess_destinations(self.world, self.x2, relax={"budget"})
        for dest in ("ATH", "LON"):
            a = next(x for x in assessment if x["destination"] == dest)
            self.assertTrue(a["possible"], a)

    def test_everyone_travels_excluding_tal_unblocks_athens_and_london_for_x2(self):
        """everyone_travels must exclude whoever actually causes the
        blockage (Tal, by computation), not an arbitrary name."""
        options = floor.find_relax_options(self.world, self.x2)
        et = [o for o in options if o["relax_key"] == "everyone_travels"]
        self.assertEqual({o["destination"] for o in et}, {"ATH", "LON"})
        self.assertEqual({o["exclude_traveler"] for o in et}, {"tal"})


class SplitDependentPersonalCapTests(unittest.TestCase):
    """Constructed case (made-up travelers, real ATH hotel/transport data)
    proving the fix searches every room-split partition, not just the
    group's cheapest one. Traveler b has a tight max_steps (3), so any room
    they sleep in - alone or shared - must be at H-ATH-2 (the only ATH
    hotel with steps<=3). Sharing one double room there (560/night) is
    cheaper for the GROUP than two singles (200+420=620/night), so it is
    the group-cheapest split - but it gives traveler a a bigger personal
    share than renting their own cheap single elsewhere. If a's personal
    cap sits between those two numbers, the group-cheapest split is
    personally unaffordable for a, and only the costlier two-singles split
    is."""

    @classmethod
    def setUpClass(cls):
        cls.world = load_world()

    @staticmethod
    def _scenario(a_cap):
        return {
            "scenario_id": "test-split-dependent-cap",
            "trip": {"start_date": "2027-04-11", "end_date": "2027-04-15"},
            "travelers": [
                {"id": "a", "name": "א", "max_steps": None, "personal_budget_ils": a_cap},
                {"id": "b", "name": "ב", "max_steps": 3, "personal_budget_ils": None},
            ],
        }

    def test_group_cheapest_split_can_break_a_cap_that_a_different_split_meets(self):
        unlimited = self._scenario(a_cap=None)
        naive_total, naive_breakdown, naive_reason = floor.price_floor(
            self.world, unlimited, "ATH", unlimited["travelers"])
        self.assertIsNone(naive_reason)
        # the group-cheapest split (no cap on a yet) shares one room
        self.assertEqual(len(naive_breakdown["lodging_plan"]), 1)
        a_naive_cost = naive_breakdown["personal_costs"]["a"]

        capped = self._scenario(a_cap=a_naive_cost - 1)
        total, breakdown, reason = floor.price_floor(self.world, capped, "ATH", capped["travelers"])
        self.assertIsNone(reason, "a costlier-for-the-group split that respects a's cap should exist")
        self.assertGreater(total, naive_total,
                            "must not reuse the group-cheapest split once it breaks a's cap")
        self.assertLessEqual(breakdown["personal_costs"]["a"], a_naive_cost - 1)
        # the escape route is exactly two separate single rooms
        self.assertEqual(len(breakdown["lodging_plan"]), 2)
        self.assertEqual({tuple(e["traveler_ids"]) for e in breakdown["lodging_plan"]},
                          {("a",), ("b",)})


class FloorRegressionTests(unittest.TestCase):
    """s1, s3 and s4's floor numbers must be exactly unchanged by the
    personal-budget-cap fix - Ran's cap is 8000 in s1 and 6000 in s3, well
    above any floor-level personal cost seen in this data, so the fix must
    be a pure no-op for those three. s2 is the one exception (Ran's cap
    there is 3200, tight enough to matter) - see DualBlockReasonTests."""

    def test_s1_floor_numbers_unchanged(self):
        world = load_world()
        s1 = load_scenario("s1")
        for dest, expected in (("ETH", 6240), ("ATH", 11205), ("LON", 21305)):
            total, _, reason = floor.price_floor(world, s1, dest, s1["travelers"])
            self.assertIsNone(reason)
            self.assertEqual(total, expected, dest)

    def test_s4_still_all_blocked_with_lon_floor_21305(self):
        world = load_world()
        s4 = load_scenario("s4")
        total, _, reason = floor.price_floor(world, s4, "LON", s4["travelers"])
        self.assertIsNone(reason)
        self.assertEqual(total, 21305)
        assessment = floor.assess_destinations(world, s4)
        for a in assessment:
            self.assertFalse(a["possible"], a)


class DualBlockReasonTests(unittest.TestCase):
    """s2's LON is blocked by TWO independent facts at once: the group
    budget floor (21305, ignoring personal caps, already exceeds the 17500
    group budget) AND Ran's own personal cap (his best-case cost, 4165,
    already exceeds his 3200 cap) separately. price_floor() must report
    both, not just whichever check happens to run first."""

    @classmethod
    def setUpClass(cls):
        cls.world = load_world()
        cls.s2 = load_scenario("s2")

    def test_s2_london_reports_both_the_group_and_rans_personal_block(self):
        total, _, reason = floor.price_floor(self.world, self.s2, "LON", self.s2["travelers"])
        self.assertIsNone(total)
        self.assertIsNotNone(reason)
        self.assertIn("רן", reason)
        self.assertIn("4165", reason)
        self.assertIn("3200", reason)
        self.assertIn("21305", reason)
        self.assertIn("17500", reason)

    def test_s2_london_still_ruled_out_in_assess_destinations(self):
        assessment = floor.assess_destinations(self.world, self.s2)
        lon = next(a for a in assessment if a["destination"] == "LON")
        self.assertFalse(lon["possible"])
        self.assertIn("רן", lon["block_reason"])
        self.assertIn("21305", lon["block_reason"])


if __name__ == "__main__":
    unittest.main()
