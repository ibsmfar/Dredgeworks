import gzip
import json
import unittest
from unittest.mock import Mock

from backfill_daily import RpcClient


class RpcCompressionTests(unittest.TestCase):
    def client(self, content, encoding=None, status=200):
        client = RpcClient("test-only", 1, 0)
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = status
        response.read.return_value = content
        response.getheader.return_value = encoding
        client._connection = Mock(return_value=connection)
        return client, connection

    def test_compressed_response_has_identical_result(self):
        result = [{"signature": "s", "value": 0.125}]
        payload = json.dumps({"result": result}).encode()
        for encoding, body in ((None, payload), ("identity", payload), ("gzip", gzip.compress(payload))):
            client, connection = self.client(body, encoding)
            self.assertEqual(client.call("method", []), result)
            self.assertEqual(connection.request.call_args.kwargs["headers"]["Accept-Encoding"], "gzip")

    def test_corrupt_compression_is_not_admitted(self):
        client, _ = self.client(b"not gzip", "gzip")
        with self.assertRaisesRegex(RuntimeError, "RPC transport failure"):
            client.call("method", [])

    def test_compressed_rpc_error_is_not_a_result(self):
        body = gzip.compress(json.dumps({"error": {"message": "invalid params"}}).encode())
        client, _ = self.client(body, "gzip")
        with self.assertRaisesRegex(RuntimeError, "RPC error"):
            client.call("method", [])

    def test_unknown_encoding_fails_closed(self):
        client, _ = self.client(b"payload", "br")
        with self.assertRaisesRegex(RuntimeError, "unsupported RPC content encoding"):
            client.call("method", [])


if __name__ == "__main__":
    unittest.main()
