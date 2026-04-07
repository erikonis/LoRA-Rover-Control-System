# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Erikas Kadiša

import unittest

from tools.serial_monitor import parse_args


class SerialMonitorArgTests(unittest.TestCase):
    def test_parse_required_ports(self):
        args = parse_args(["--ports", "COM5", "COM8", "--baud", "115200"])
        self.assertEqual(args.ports, ["COM5", "COM8"])
        self.assertEqual(args.baud, 115200)


if __name__ == "__main__":
    unittest.main()
