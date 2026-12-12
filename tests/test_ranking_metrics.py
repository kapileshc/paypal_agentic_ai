import unittest
from importlib.util import find_spec


@unittest.skipUnless(find_spec("ir_measures"), "Requires the eval extra")
class RankingMetricsTests(unittest.TestCase):
    @staticmethod
    def group(ranking):
        from paypal_agent.evaluations.ranking_metrics import score_group
        return score_group([{"query": "find invoice", "target": "invoice",
                             "rankings": {"vector": ranking}}], "vector")

    def test_rank_two_and_missing(self):
        means = self.group(["wrong", "invoice"])["means"]
        self.assertEqual((means["R@1"], means["R@5"], means["RR@5"]), (0, 1, .5))
        self.assertAlmostEqual(means["nDCG@5"], .63092975)
        self.assertTrue(all(v == 0 for v in self.group([])["means"].values()))

    def test_rank_drop_detected_even_if_recall_at_five_holds(self):
        from paypal_agent.evaluations.ranking_metrics import regressions
        old = {"groups": {"50": {"vector": self.group(["invoice"])}}}
        new = {"groups": {"50": {"vector": self.group(["wrong", "invoice"])}}}
        self.assertEqual({item["metric"] for item in regressions(new, old)}, {"R@1", "RR@5", "nDCG@5"})
        self.assertEqual(regressions(old, old), [])
        new["groups"]["50"]["vector"]["queries"]["find invoice"]["target"] = "different"
        with self.assertRaises(ValueError):
            regressions(new, old)
