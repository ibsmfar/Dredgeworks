import json
import unittest
from .run_multicoin import verify_inspection


class InspectionTests(unittest.TestCase):
    def test_persisted_integer_keys(self):
        audit={'bucket_counts':{0:10,4:8},'digest':'abc','labels':18}
        verify_inspection(audit,json.loads(json.dumps(audit)))

    def test_actual_change_still_rejected(self):
        with self.assertRaises(ValueError):
            verify_inspection({'digest':'a'},{'digest':'b'})


if __name__=='__main__': unittest.main()
