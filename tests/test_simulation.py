# SPDX-License-Identifier: MIT
"""Short run of the simulator: eight simulated minutes with nine nodes, one of which fails."""

import importlib.util
import json
import os
import sys
import unittest

SIMULATION = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "simulation")
sys.path.insert(0, SIMULATION)


@unittest.skipUnless(importlib.util.find_spec("greenlet"), "the simulator needs greenlet")
class SimulationTests(unittest.TestCase):
    def test_runs_match_the_stored_recording(self):
        """The firmware of today gives the same runs as those in simulation/results/demo.json."""
        from record import record

        with open(os.path.join(SIMULATION, "results", "demo.json")) as file:
            stored = json.load(file)["runs"]
        for name, improved in (("submitted", False), ("reliable", True)):
            with self.subTest(firmware=name):
                run, _ = record(4, improved, 1)
                self.assertEqual(json.loads(json.dumps(run)), stored[f"{name}/4"])
                self.assertTrue(any(delay is not None for _, _, delay in run))


if __name__ == "__main__":
    unittest.main()
