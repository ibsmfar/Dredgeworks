import unittest
from rl_trader.fresh_validation_prepare import select


class FreshSelectionTests(unittest.TestCase):
    def test_membership_is_order_independent_and_excludes_seen(self):
        rows = [dict(mint=str(i), pool='pool', migrated_epoch=i) for i in range(200)]
        a = select(rows, {'1', '2'}, 100)
        self.assertEqual(a, select(list(reversed(rows)), {'1', '2'}, 100))
        self.assertEqual(len(a), 100)
        self.assertFalse({'1', '2'} & {r['mint'] for r in a})

    def test_quality_and_future_returns_do_not_change_selection(self):
        rows = [dict(mint=str(i)) for i in range(200)]
        before = [r['mint'] for r in select(rows, set())]
        changed = [dict(r, future_return=i, bundle_complete=i % 2) for i, r in enumerate(rows)]
        self.assertEqual(before, [r['mint'] for r in select(changed, set())])
