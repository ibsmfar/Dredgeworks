import hashlib, unittest
from zeta.execution.pump_events import LAYOUTS, decode_event


class EventSchemaTests(unittest.TestCase):
    def payload(self, name, fields):
        data = hashlib.sha256(("event:" + name).encode()).digest()[:8]
        for field, kind in fields:
            if kind == "string":
                data += b"\x03\x00\x00\x00buy"
            else:
                data += bytes(
                    {
                        "u8": 1,
                        "u16": 2,
                        "u64": 8,
                        "i64": 8,
                        "i128": 16,
                        "pubkey": 32,
                        "bool": 1,
                    }[kind]
                )
        return data

    def test_new_and_older_complete_layouts(self):
        for name, extra in [("BuyEvent", 2), ("SellEvent", 2), ("CreatePoolEvent", 3)]:
            fields = LAYOUTS[name]
            current = decode_event(self.payload(name, fields))
            self.assertIn(fields[-1][0], current)
            older = decode_event(self.payload(name, fields[:-extra]))
            self.assertNotIn(fields[-1][0], older)

    def test_truncated_and_unknown_suffix_rejected(self):
        data = self.payload("BuyEvent", LAYOUTS["BuyEvent"])
        for bad in (data[:-1], data + b"\x00"):
            with self.assertRaises(ValueError):
                decode_event(bad)
