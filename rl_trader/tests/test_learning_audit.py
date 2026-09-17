import unittest
from rl_trader.learning_audit import fill_category


class LearningAuditTests(unittest.TestCase):
    def test_repeated_request_distinguishes_retry_from_drift(self):
        self.assertEqual(fill_category(1, None, False), 'changed_request')
        self.assertEqual(fill_category(1, 0, True), 'changed_request')
        self.assertEqual(fill_category(1, 1, False), 'repeated_after_unfilled')
        self.assertEqual(fill_category(1, 1, True), 'repeated_after_fulfilled')


if __name__=='__main__':
    unittest.main()
