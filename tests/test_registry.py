import unittest
from paypal_agent.catalog.registry import Registry, Tool


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        self.read = Tool("invoice.read", "Read invoice status", frozenset({"invoice:read"}))
        self.write = Tool("invoice.send", "Send invoice", frozenset({"invoice:write"}), True)
        self.registry.register(self.read)
        self.registry.register(self.write)

    def test_permissions_filter_both_reads_and_writes(self):
        self.assertEqual(self.registry.search("invoice", frozenset()), [])
        self.assertEqual(self.registry.search("invoice", frozenset({"invoice:read"})), [self.read])

    def test_duplicate_identifier_rejected(self):
        with self.assertRaises(ValueError):
            self.registry.register(self.read)

    def test_empty_and_unmatched_queries_return_no_candidate(self):
        for query in ["", "unrelated"]:
            self.assertEqual(self.registry.search(query, frozenset({"invoice:read"})), [])

    def test_candidate_budget(self):
        self.assertEqual(len(self.registry.search("invoice", frozenset({"invoice:read", "invoice:write"}), 1)), 1)
        with self.assertRaises(ValueError):
            self.registry.search("invoice", frozenset(), 0)


if __name__ == "__main__":
    unittest.main()
