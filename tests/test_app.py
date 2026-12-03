"""Exercise the public HTTP API and check candidates against the input image."""
from base64 import b64decode
from hashlib import sha256
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import sys
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import Handler


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.worker = Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.worker.join()
        cls.server.server_close()

    def get(self, path):
        with urlopen(self.url + path, timeout=10) as response:
            return response.read()

    def analyze(self, image, query="mode=gap"):
        request = Request(self.url + "/api/analyze?" + query, data=image,
                          headers={"Content-Type": "application/octet-stream"})
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    def test_demo_outcomes_and_exported_ranges(self):
        expected = {"contiguous": ("unique", 1), "reverse": ("unique", 1),
                    "ambiguous": ("ambiguous", 2), "overwritten": ("none", 0)}
        catalog = json.loads(self.get("/api/samples"))["samples"]
        self.assertEqual({s["id"] for s in catalog}, expected.keys())
        for sample in catalog:
            with self.subTest(sample=sample["id"]):
                image = self.get(sample["url"])
                run = self.analyze(image)
                manifest = run["manifest"]
                self.assertEqual(manifest["image_sha256"], sha256(image).hexdigest())
                self.assertEqual(manifest["image_bytes"], len(image))
                entry, = manifest["headers"]
                self.assertEqual((entry["status"], len(run["files"])), expected[sample["id"]])
                for candidate in entry["candidates"]:
                    recovered = b64decode(run["files"][candidate["file"]], validate=True)
                    self.assertEqual(len(recovered), candidate["bytes"])
                    self.assertEqual(sha256(recovered).hexdigest(), candidate["sha256"])
                    self.assertTrue(candidate["layouts"])
                    for layout in candidate["layouts"]:
                        self.assertEqual(b"".join(image[a:b] for a,b in layout), recovered)
                    with Image.open(BytesIO(recovered)) as picture:
                        self.assertEqual(picture.format, "JPEG")
                        picture.load()

    def test_physical_order_changes_baseline_result(self):
        for sample, outcome in (("contiguous", "unique"), ("reverse", "none")):
            with self.subTest(sample=sample):
                raw = self.get(f"/samples/{sample}.img")
                run = self.analyze(raw, "mode=contiguous")
                self.assertEqual(run["manifest"]["headers"][0]["status"], outcome)

    def test_empty_input_rejected(self):
        with self.assertRaises(HTTPError) as caught:
            self.analyze(b"")
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()


if __name__ == "__main__":
    unittest.main()
