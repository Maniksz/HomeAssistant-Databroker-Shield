"""Smoke test: the package and its command-line entry module import."""

import importlib
import unittest


class PackageImportTest(unittest.TestCase):
    def test_package_and_entry_module_import(self) -> None:
        package = importlib.import_module("databroker_shield")
        entry = importlib.import_module("databroker_shield.__main__")

        self.assertEqual(package.__name__, "databroker_shield")
        self.assertEqual(entry.__name__, "databroker_shield.__main__")


if __name__ == "__main__":
    unittest.main()
