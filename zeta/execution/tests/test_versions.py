import unittest
from zeta.execution.versions import normalize, transaction_config
from zeta.execution.market import migrations
from zeta.execution.base58 import b58encode
import base64, struct


class VersionTests(unittest.TestCase):
    def tx(self, v, config=None):
        m = {"accountKeys": ["a", "b"], "instructions": [{"programIdIndex": 1}]}
        if config is not None:
            m["transactionConfig"] = config
        return {"version": v, "transaction": {"message": m}, "meta": {}}

    def test_v1_total_priority_fee(self):
        t = self.tx(
            1,
            {
                "computeUnitLimit": 30000,
                "loadedAccountsDataSizeLimit": 200000,
                "priorityFee": 5000,
            },
        )
        v, c = transaction_config(t)
        self.assertEqual(v, 1)
        self.assertEqual(c["priorityFee"], 5000)
        self.assertEqual(
            normalize(t)["transaction"]["message"]["instructions"][0]["programId"], "b"
        )

    def test_missing_config_fails(self):
        with self.assertRaises(ValueError):
            normalize(self.tx(1))

    def test_unknown_version_fails(self):
        with self.assertRaises(ValueError):
            normalize(self.tx(2))

    def test_lookup_addresses_not_duplicated(self):
        t = self.tx(0)
        t["meta"]["loadedAddresses"] = {"writable": ["c"], "readonly": []}
        t["transaction"]["message"]["instructions"][0]["programIdIndex"] = 2
        self.assertEqual(
            normalize(t)["transaction"]["message"]["instructions"][0]["programId"], "c"
        )
