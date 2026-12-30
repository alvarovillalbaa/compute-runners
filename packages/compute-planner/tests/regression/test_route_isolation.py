"""T1: changing one returned route must not change the shared defaults."""
import unittest

from compute_planner import providers_for


class RouteIsolationTests(unittest.TestCase):
    def test_mutating_returned_recommendations_preserves_defaults(self):
        original = providers_for("pretrain_smoke")
        expected = list(original)
        try:
            original.clear()
            self.assertEqual(providers_for("pretrain_smoke"), expected)
        finally:
            # Avoid contaminating other tests when reproducing the old defect.
            original[:] = expected


if __name__ == "__main__":
    unittest.main()
