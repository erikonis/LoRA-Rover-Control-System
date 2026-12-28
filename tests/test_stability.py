# SPDX-License-Identifier: MIT
"""Nodes that are switched on stay visible and reachable. Each case was a fault of the firmware."""

import importlib.util
import os
import sys
import unittest

SIMULATION = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "simulation")
sys.path.insert(0, SIMULATION)


@unittest.skipUnless(importlib.util.find_spec("greenlet"), "the simulator needs greenlet")
class StabilityTests(unittest.TestCase):
    def test_beacons_do_not_cover_each_other(self):
        """All nodes changed their mode in the same second and then sent at the same moments."""
        import stability

        for name in stability.NETWORKS:
            with self.subTest(network=name):
                found = stability.steady(name, (1, 2))
                self.assertLess(found["beacons lost"], 0.12)
                self.assertLess(found["longest silence"], 100)  # NODE_SILENT_MS in dashboard/script.js
                self.assertGreater(found["delivered"], 0.95)

    def test_message_takes_the_relay_when_the_direct_link_breaks(self):
        """The old route was kept for up to three minutes."""
        import stability

        for seed in (1, 2, 3, 4):
            with self.subTest(seed=seed):
                self.assertGreater(stability.broken_link(seed), 0.95)

    def test_node_is_heard_after_a_restart(self):
        """The others took its new messages for old ones."""
        import stability

        for seed in (1, 2, 6):
            with self.subTest(seed=seed):
                self.assertEqual(stability.restart(seed), 1)

    def test_rover_commands_are_confirmed(self):
        """The last confirmation went to all nodes, so it was sent only once."""
        import stability

        for seed in (4, 7):
            with self.subTest(seed=seed):
                self.assertEqual(stability.rover_commands(seed), 1)

    def test_quiet_network_stays_quiet(self):
        """Every beacon of the controller woke all nodes from the QUIET mode."""
        from gateway import Gateway
        from stability import NETWORKS

        positions, roles = NETWORKS["desk, 4 nodes"]
        gateway = Gateway(positions, dict(zip(positions, roles)), seed=2)
        gateway.sim.channel.fading_db = 0.3
        gateway.run(400)
        changes = []
        for node in gateway.sim.nodes.values():
            node.mesh._set_mode = changes.append
        gateway.run(400)
        self.assertEqual(changes, [])

    def test_controller_learns_the_role_of_every_node(self):
        from gateway import Gateway
        from stability import NETWORKS

        positions, roles = NETWORKS["demo, 6 nodes"]
        roles = dict(zip(positions, roles))
        gateway = Gateway(positions, roles, seed=8)
        gateway.run(60)
        known = gateway.controller.mesh.topo_tracker.roles
        self.assertEqual({n: known.get(n) for n in roles if n != 1}, {n: r for n, r in roles.items() if n != 1})
        gateway.receive("ble", "NEIGHBORS")
        self.assertIn(["ble", "MESH_ROLE:6|E"], gateway.run(1))


if __name__ == "__main__":
    unittest.main()
