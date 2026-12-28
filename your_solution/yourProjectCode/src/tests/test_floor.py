"""
Unit tests for floor.py - pure Python, no LLM call, no network. One fault
(or one fact) per test. The exact floor numbers below (8800 / 13285 /
21305) were computed by floor.py itself and cross-checked by hand against
transport.json/hotels.json/rules.json - they are pinned here, not in any
product code, so a change to the real pricing data or to the floor formula
shows up as a failing test instead of silently drifting.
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

    def test_eth_floor_is_8800(self):
        """Eilat: cheapest bus (120 pp each way) + cheapest steps-qualifying
        hotel (H-ETH-2, since Dana's max_steps=10 rules out H-ETH-3) for 5
        people over 4 nights. No local transport, no documents, in Eilat."""
        total, breakdown, reason = floor.price_floor(self.world, self.s1, "ETH", self.s1["travelers"])
        self.assertIsNone(reason)
        self.assertEqual(total, 8800)
        self.assertEqual(breakdown["cheapest_hotel"], "H-ETH-2")

    def test_ath_floor_is_13285(self):
        """Athens: only H-ATH-2 fits Dana's max_steps=10 (H-ATH-1/3 don't)."""
        total, breakdown, reason = floor.price_floor(self.world, self.s1, "ATH", self.s1["travelers"])
        self.assertIsNone(reason)
        self.assertEqual(total, 13285)
        self.assertEqual(breakdown["cheapest_hotel"], "H-ATH-2")

    def test_lon_floor_is_21305(self):
        """London: matches PLAN.md's own worked example exactly - the one
        destination where that document's number and this computation
        agree (its Eilat/Athens examples were rough estimates, not exact;
        see the audit notes for the real numbers)."""
        total, breakdown, reason = floor.price_floor(self.world, self.s1, "LON", self.s1["travelers"])
        self.assertIsNone(reason)
        self.assertEqual(total, 21305)
        self.assertEqual(breakdown["cheapest_hotel"], "H-LON-3")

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


if __name__ == "__main__":
    unittest.main()
