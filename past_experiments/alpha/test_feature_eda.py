import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np

from feature_eda import connect_output, materialize_features, weighted_quantiles


class FeatureEdaTests(unittest.TestCase):
    def test_coin_balanced_weighted_quantiles(self):
        values = np.array([1.0, 2.0, 100.0])
        weights = np.array([0.5, 0.5, 1.0])
        self.assertEqual(weighted_quantiles(values, weights, [0.5]), [2.0])

    def test_causal_features_and_unresolved_tie(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect_output(Path(tmp) / "test.sqlite")
            base = (
                "d", "m", "p", None, 0, "buy", 1, 1.0, 0.1, 0.1, 0.1, 10.0,
                100, "policy", 0, "swap-decoder-input-v1", 1, "transaction_net_aggregate",
            )
            sql = """INSERT INTO base_swaps(day,mint,pool,signature,block_time,slot,
            transaction_index,source_event_index,side,direction_buy,sol_amount,execution_price_sol,
            pool_price_sol,observed_price_sol,quote_reserve_sol,graduation_epoch,source_policy,
            source_page,source_projection,decimal_audit_ok,quality_flags)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
            conn.execute(sql, (base[0],base[1],base[2],"a",110,1,1,*base[4:]))
            conn.execute(sql, (base[0],base[1],base[2],"b",120,2,None,*base[4:]))
            conn.execute(sql, (base[0],base[1],base[2],"c",120,2,None,*base[4:]))
            conn.commit()
            result = materialize_features(conn, Path(tmp) / "status.json")
            self.assertEqual(result["feature_rows"], 3)
            rows = conn.execute("SELECT order_status,price_change_simple FROM swaps ORDER BY id").fetchall()
            self.assertEqual(rows[0][0], "resolved")
            self.assertIsNone(rows[1][1])
            self.assertIsNone(rows[2][1])
            conn.close()


if __name__ == "__main__":
    unittest.main()
