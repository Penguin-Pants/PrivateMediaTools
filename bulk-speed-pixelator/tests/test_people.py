"""Tests for the marked people of a job (D-027, D-028).

Run: python -m unittest tests.test_people
The face tests use synthetic cartoon portraits and the real models. Rules about scores use made-up vectors, because
no cartoon can stand for two different real people.
"""
import http.client
import json
import os
import tempfile
import threading
import unittest
import warnings
from pathlib import Path
from unittest import mock

warnings.filterwarnings("ignore")

import sys  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import numpy  # noqa: E402
from PIL import Image  # noqa: E402

import jobfile  # noqa: E402
import make_fixtures as fx  # noqa: E402
import people  # noqa: E402
import pixelator_server as ps  # noqa: E402

FACE = {"x": 60, "y": 10, "w": 200, "h": 240}  # around the face of fx.cartoon()
NOISE = {"x": 0, "y": 0, "w": 200, "h": 200}


def unit(*values):
    vector = numpy.zeros(people.SIZE)
    vector[:len(values)] = values
    return (vector / numpy.linalg.norm(vector)).tolist()


def tilted(cosine):
    """A unit vector whose cosine with unit(1) is the given value."""
    return unit(cosine, (1 - cosine ** 2) ** 0.5)


def portrait(width=1600, height=1200, face_width=640, at=(300, 200)):
    """A photo with one cartoon face. Returns the photo and the box around the face."""
    image = Image.new("RGB", (width, height), (120, 130, 140))
    face = fx.cartoon().resize((face_width, face_width * 260 // 320))
    image.paste(face, at)
    scale = face_width / 320
    return image, {"x": at[0] + 60 * scale, "y": at[1] + 10 * scale, "w": 200 * scale, "h": 240 * scale}


class FaceTest(unittest.TestCase):
    def test_a_face_has_the_same_vector_at_other_sizes(self):
        big, big_box = portrait(face_width=640)
        small, small_box = portrait(1000, 800, 240, (100, 80))
        a, b = people.embed(big, big_box), people.embed(small, small_box)
        self.assertEqual(len(a), people.SIZE)
        self.assertAlmostEqual(float(numpy.linalg.norm(a)), 1.0, places=4)
        self.assertGreaterEqual(float(numpy.dot(a, b)), people.LIMIT)

    def test_no_vector_without_a_clear_face(self):
        image = fx.noise(400, 300, numpy.random.default_rng(1))
        with self.assertRaisesRegex(people.NoFace, "No face"):
            people.embed(image, NOISE)

    def test_no_vector_for_a_small_face(self):
        image, box = portrait(1000, 800, 80, (100, 80))  # the face is about 40 px wide
        with self.assertRaises(people.NoFace):
            people.embed(image, box)

    def test_size_rule(self):
        people.check_size(48)
        with self.assertRaisesRegex(people.NoFace, "smaller than 48"):
            people.check_size(47.9)

    def test_two_faces_in_one_box(self):
        image = Image.new("RGB", (1400, 700), (120, 130, 140))
        for x in (50, 700):
            image.paste(fx.cartoon().resize((640, 520)), (x, 80))
        with self.assertRaisesRegex(people.NoFace, "More than one"):
            people.embed(image, {"x": 0, "y": 0, "w": 1400, "h": 700})


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "people.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_match_needs_the_limit(self):
        store = people.People()
        first = store.mark(unit(1))
        self.assertEqual(store.match(tilted(people.LIMIT + 0.02)), first)
        self.assertIsNone(store.match(tilted(people.LIMIT - 0.02)))
        self.assertIsNone(people.People().match(unit(1)))

    def test_best_person_and_mean_of_examples(self):
        store = people.People()
        one, two = store.mark(unit(1)), store.mark(unit(0, 1))
        self.assertEqual(store.match(unit(1, 0.2)), one)
        self.assertEqual(store.match(unit(0.2, 1)), two)
        store.mark(unit(0, 1), one)  # the template of the first person is now between both
        self.assertEqual(store.match(unit(1, 1)), one)

    def test_summary_has_names_and_counts_but_no_vectors(self):
        store = people.People()
        store.mark(unit(1))
        person = store.mark(unit(0, 1))
        store.mark(unit(0, 1, 0.1), person)
        self.assertEqual(store.summary(), [{"id": "p1", "name": "Person 1", "examples": 1},
                                           {"id": "p2", "name": "Person 2", "examples": 2}])

    def test_the_newest_five_examples_count(self):
        store = people.People()
        person = store.mark(unit(1))
        for i in range(7):
            store.mark(unit(1, 0.01 * i), person)
        self.assertEqual(store.summary()[0]["examples"], people.MAX_EXAMPLES)

    def test_a_limit_on_the_number_of_people(self):
        store = people.People()
        for i in range(people.MAX_PEOPLE):
            store.mark(unit(i + 1, 1))
        with self.assertRaisesRegex(people.NoFace, "at most"):
            store.mark(unit(1, 5))

    def test_an_unknown_person_is_refused(self):
        with self.assertRaises(KeyError):
            people.People().mark(unit(1), "p9")

    def test_a_removed_person_is_gone_and_the_number_is_not_used_again(self):
        store = people.People()
        store.mark(unit(1))
        store.mark(unit(0, 1))
        store.remove("p1")
        self.assertEqual([p["id"] for p in store.summary()], ["p2"])
        self.assertIsNone(store.match(unit(1)))
        self.assertEqual(store.mark(unit(1, 1, 1)), "p3")

    def test_a_job_keeps_the_vectors_in_its_folder_and_reads_them_back(self):
        store = people.People(self.file)
        store.mark(unit(1))
        data = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual((data["format"], data["version"]), ("private-media-tools-people", 1))
        self.assertEqual(len(data["people"][0]["examples"][0]), people.SIZE)
        again = people.People(self.file)
        self.assertEqual(again.summary(), store.summary())
        self.assertEqual(again.match(unit(1)), "p1")
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], ["people.json"])  # no temporary file left

    def test_without_a_file_nothing_is_written(self):
        store = people.People()
        store.mark(unit(1))
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_a_damaged_file_is_empty_and_the_user_is_told(self):
        self.file.write_text("{", encoding="utf-8")
        store = people.People(self.file)
        self.assertEqual(store.summary(), [])
        self.assertIn("could not be read", store.warning)
        store.mark(unit(1))  # the next mark writes a good file
        self.assertEqual(people.People(self.file).summary()[0]["examples"], 1)

    def test_a_file_with_a_wrong_shape_is_not_used(self):
        for bad in ({"format": "other", "version": 1, "people": []},
                    {"format": people.FORMAT, "version": 2, "people": []},
                    {"format": people.FORMAT, "version": 1, "people": [{"id": "p1", "examples": [[1, 2]]}]},
                    {"format": people.FORMAT, "version": 1, "people": [{"id": "p1", "examples": [["a"] * people.SIZE]}]}):
            self.file.write_text(json.dumps(bad), encoding="utf-8")
            self.assertEqual(people.People(self.file).summary(), [], bad)

    def test_delete_removes_the_file_and_everyone(self):
        store = people.People(self.file)
        store.mark(unit(1))
        store.delete()
        self.assertFalse(self.file.exists())
        self.assertEqual(store.summary(), [])
        store.delete()  # nothing left to delete


class ServerTest(unittest.TestCase):
    """The server with a job of three portraits and a photo of noise."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "Party"
        for sub in ("originals", "edited", "covered", "share"):
            (self.folder / sub).mkdir(parents=True)
        for name in ("a.jpg", "b.jpg"):
            portrait()[0].save(self.folder / "originals" / name, quality=95)
        portrait(2000, 1500, 80, (700, 500))[0].save(self.folder / "originals" / "far.jpg", quality=95)
        fx.noise(400, 300, numpy.random.default_rng(2)).save(self.folder / "originals" / "n.png")
        jobfile.write_json(self.folder / "job.json", {
            "format": jobfile.FORMAT, "version": 1, "name": "Party", "state": "ready",
            "items": [{**jobfile.new_item("photo", f"originals/{n}"), "id": n.split(".")[0]}
                      for n in ("a.jpg", "b.jpg", "far.jpg", "n.png")]})
        with mock.patch.dict(os.environ, {jobfile.VARIABLE: str(self.folder)}):
            self.server = ps.make_server(pick=str(self.folder), boxes=Path(self.tmp.name) / "app-data")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.session = json.loads(self.call("POST", "/api/start")[2])["opened"]["session"]
        self.box = portrait()[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, token=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"X-Pixelator-Token": self.server.token} if token else {}
        conn.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
        res = conn.getresponse()
        out = (res.status, dict(res.getheaders()), res.read())
        conn.close()
        return out

    def post(self, path, photo, value=None, session=None):
        extra = f"&id={photo}" if photo else ""
        status, _, body = self.call("POST", f"{path}?session={session or self.session}{extra}", value or {})
        return status, json.loads(body)

    def mark(self, photo="a", person=None):
        return self.post("/api/people/mark", photo, {"box": self.box, "person": person})

    def test_start_and_open_say_who_is_marked_and_that_matching_works(self):
        reply = json.loads(self.call("POST", "/api/start")[2])["opened"]
        self.assertEqual((reply["people"], reply["recognition"]), ([], True))
        self.session = reply["session"]
        self.mark()
        reply = json.loads(self.call("POST", "/api/pick")[2])
        self.assertEqual(reply["people"], [{"id": "p1", "name": "Person 1", "examples": 1}])

    def test_marking_makes_a_person_and_never_sends_vectors_to_the_page(self):
        status, body = self.mark()
        self.assertEqual(status, 200)
        self.assertEqual(body["person"], "p1")
        self.assertEqual(body["people"], [{"id": "p1", "name": "Person 1", "examples": 1}])
        self.assertNotIn("examples\": [", json.dumps(body))
        data = json.loads((self.folder / "people.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["people"][0]["examples"]), 1)

    def test_the_same_face_in_another_photo_is_suggested_and_a_suggestion_changes_nothing(self):
        self.mark()
        status, body = self.post("/api/people/matches", "b", {"boxes": [self.box, NOISE]})
        self.assertEqual((status, body["matches"]), (200, ["p1", None]))
        for _ in range(2):  # asking again, for example after approval, never adds examples
            self.post("/api/people/matches", "b", {"boxes": [self.box]})
        self.assertEqual(self.post("/api/people/matches", "b", {"boxes": []})[1]["people"][0]["examples"], 1)

    def test_a_small_face_gets_no_suggestion_and_cannot_be_marked(self):
        self.mark()
        far = {"x": 700 + 60 * 0.25, "y": 500 + 10 * 0.25, "w": 50, "h": 60}  # a face of about 39 px
        self.assertEqual(self.post("/api/people/matches", "far", {"boxes": [far]})[1]["matches"], [None])
        status, body = self.post("/api/people/mark", "far", {"box": far, "person": None})
        self.assertEqual(status, 422)
        self.assertTrue(body["error"])

    def test_a_box_without_a_face_cannot_be_marked(self):
        status, body = self.post("/api/people/mark", "n", {"box": NOISE, "person": None})
        self.assertEqual((status, "No face" in body["error"]), (422, True))
        self.assertFalse((self.folder / "people.json").exists())

    def test_another_example_of_a_person_and_an_unknown_person(self):
        self.mark()
        status, body = self.mark("b", "p1")
        self.assertEqual((status, body["people"][0]["examples"]), (200, 2))
        self.assertEqual(self.mark("b", "p7")[0], 422)

    def test_remove_one_person_and_delete_all_face_data(self):
        self.mark()
        status, body = self.post("/api/people/remove", None, {"person": "p1"})
        self.assertEqual((status, body["people"]), (200, []))
        self.mark()
        status, body = self.post("/api/people/delete", None)
        self.assertEqual((status, body["people"]), (200, []))
        self.assertFalse((self.folder / "people.json").exists())
        self.assertEqual(self.post("/api/people/matches", "b", {"boxes": [self.box]})[1]["matches"], [None])

    def test_matches_need_the_token_the_session_and_good_boxes(self):
        self.assertEqual(self.call("POST", f"/api/people/matches?session={self.session}&id=a", {"boxes": []}, token=False)[0], 401)
        self.assertEqual(self.post("/api/people/matches", "a", {"boxes": []}, session="old")[0], 409)
        self.assertEqual(self.post("/api/people/mark", None, {"box": self.box})[0], 404)
        self.assertEqual(self.post("/api/people/matches", "a", {"boxes": [{"x": 0}]})[0], 400)
        self.assertEqual(self.post("/api/people/matches", "a", {"boxes": [self.box] * 201})[0], 400)
        self.assertEqual(self.post("/api/people/mark", "a", {"box": {"x": "0", "y": 0, "w": 5, "h": 5}})[0], 400)
        self.assertEqual(self.post("/api/people/delete", None, session="old")[0], 409)

    def test_the_job_files_are_unchanged(self):
        before = (self.folder / "job.json").read_bytes()
        self.mark()
        self.post("/api/people/matches", "b", {"boxes": [self.box]})
        self.assertEqual((self.folder / "job.json").read_bytes(), before)
        self.assertEqual(sorted(p.name for p in (self.folder / "originals").iterdir()), ["a.jpg", "b.jpg", "far.jpg", "n.png"])
        self.assertFalse((Path(self.tmp.name) / "app-data").exists())

    def test_a_plain_folder_keeps_face_data_in_memory_only(self):
        photos = Path(self.tmp.name) / "photos"
        photos.mkdir()
        portrait()[0].save(photos / "x.jpg", quality=95)
        server = ps.make_server(pick=str(photos), boxes=Path(self.tmp.name) / "plain-data")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]

        def ask(path, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            conn.request("POST", path, body=json.dumps(body or {}), headers={"X-Pixelator-Token": server.token})
            res = conn.getresponse()
            return res.status, json.loads(res.read())
        session = ask("/api/pick")[1]["session"]
        status, body = ask(f"/api/people/mark?session={session}&id=x.jpg", {"box": self.box})
        self.assertEqual((status, body["people"][0]["examples"]), (200, 1))
        self.assertEqual(ask(f"/api/people/matches?session={session}&id=x.jpg", {"boxes": [self.box]})[1]["matches"], ["p1"])
        for folder in (photos, Path(self.tmp.name) / "plain-data"):
            self.assertFalse([p for p in folder.rglob("*") if "people" in p.name], folder)
        self.assertEqual(ask("/api/pick")[1]["people"], [])  # opening a folder again starts without people


if __name__ == "__main__":
    unittest.main()
