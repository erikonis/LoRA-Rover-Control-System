# SPDX-License-Identifier: MIT
"""Short run of the simulator: eight simulated minutes with nine nodes, one of which fails."""

import importlib.util
import os
import sys
import unittest

SIMULATION = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "simulation")
sys.path.insert(0, SIMULATION)


@unittest.skipUnless(importlib.util.find_spec("greenlet"), "the simulator needs greenlet")
class SimulationTests(unittest.TestCase):
    def test_run_can_be_repeated_and_the_commands_arrive(self):
        from record import record

        for improved in (False, True):
            with self.subTest(improved=improved):
                run, _ = record(4, improved, 1)
                self.assertEqual(run, record(4, improved, 1)[0])
                if improved:
                    self.assertGreater(sum(delay is not None for _, _, delay in run), 0.9 * len(run))


if __name__ == "__main__":
    unittest.main()
