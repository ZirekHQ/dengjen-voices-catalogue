"""Tests for catalogue.py. Run: python3 -m unittest"""

import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import catalogue

OLD, NEW = "a" * 40, "b" * 40
CONFIG = b'{"audio": 1}'
MODEL_SHA = "c" * 64
INVALID_PHONEME_TYPES = [5, "", "Rules", "a" * 33]


def piper_list(config=CONFIG):
    """Piper's own format: MD5 digests and paths without a revision."""
    files = {
        "ku/ku.onnx": {"size_bytes": 9, "md5_digest": "0" * 32},
        "ku/ku.onnx.json": {
            "size_bytes": len(config),
            "md5_digest": hashlib.md5(config).hexdigest(),
        },
    }
    return {"ku": {"key": "ku", "name": "x", "quality": "medium", "files": files}}


def records(config=CONFIG):
    return {
        "ku/ku.onnx": {"size": 9, "lfs": {"oid": MODEL_SHA}},
        "ku/ku.onnx.json": {"size": len(config)},
    }


def answers_with(config):
    """Answers in which Piper's list, the file records and the download agree on `config`."""
    return {"piper": piper_list(config), "found": records(config), "config": config}


def hugging_face(piper=None, found=None, config=CONFIG):
    """Replaces every request with fixed answers."""
    bodies = {"voices.json": json.dumps(piper or piper_list()).encode()}
    return mock.patch.multiple(
        catalogue,
        newest_revision=lambda: NEW,
        file_records=lambda revision: found or records(),
        download=lambda revision, path: bodies.get(path, config),
    )


def pinned():
    with hugging_face():
        return catalogue.build(OLD)


def problems(voices):
    return catalogue.problems(catalogue.encode(voices))


class Build(unittest.TestCase):
    def test_pins_the_revision_and_uses_sha256(self):
        self.assertEqual(
            pinned()["ku"]["files"],
            {
                f"{OLD}/ku/ku.onnx": {"size_bytes": 9, "sha256_digest": MODEL_SHA},
                f"{OLD}/ku/ku.onnx.json": {
                    "size_bytes": len(CONFIG),
                    "sha256_digest": hashlib.sha256(CONFIG).hexdigest(),
                },
            },
        )

    def assert_refused(self, message, **answers):
        with hugging_face(**answers), self.assertRaisesRegex(catalogue.CatalogueError, message):
            catalogue.build(OLD)

    def test_refuses_a_file_that_the_repository_does_not_have(self):
        self.assert_refused(
            "ku/ku.onnx: in Piper's list but not in the repository",
            found={"ku/ku.onnx.json": {"size": len(CONFIG)}},
        )

    def test_refuses_a_recorded_size_that_differs(self):
        self.assert_refused(
            "ku/ku.onnx: the recorded size differs",
            found=records() | {"ku/ku.onnx": {"size": 8, "lfs": {"oid": MODEL_SHA}}},
        )

    def test_refuses_a_small_file_with_other_content_or_size(self):
        self.assert_refused("the MD5 differs", config=CONFIG.swapcase())
        self.assert_refused("the downloaded size differs", config=CONFIG + b" ")

    def test_copies_the_phoneme_type_from_the_config(self):
        with hugging_face(**answers_with(b'{"phoneme_type": "rules"}')):
            self.assertEqual(catalogue.build(OLD)["ku"]["phoneme_type"], "rules")

    def test_a_config_without_a_phoneme_type_is_espeak(self):
        self.assertEqual(pinned()["ku"]["phoneme_type"], "espeak")
        with hugging_face(**answers_with(b'{"phoneme_type": null}')):
            self.assertEqual(catalogue.build(OLD)["ku"]["phoneme_type"], "espeak")

    def test_refuses_an_invalid_phoneme_type_in_a_config(self):
        for value in INVALID_PHONEME_TYPES:
            with self.subTest(value):
                config = json.dumps({"phoneme_type": value}).encode()
                self.assert_refused(
                    "ku/ku.onnx.json: the phoneme type is not valid", **answers_with(config)
                )

    def test_refuses_a_config_that_is_not_a_json_object(self):
        for config in [b"[]", b"{", b"\xff", b"[" * 200_000]:
            with self.subTest(config[:9]):
                self.assert_refused(
                    "ku/ku.onnx.json: the config is not a JSON object", **answers_with(config)
                )

    def test_uses_only_the_config_named_after_the_voice(self):
        types = {"ku/a.onnx.json": "rules", "ku/ku.onnx.json": "pinyin", "ku/z.json": ""}
        by_path = {path: ({}, name) for path, name in types.items()}
        voice = catalogue.pinned_voice(OLD, "ku", {"files": types}, by_path)
        self.assertEqual(voice["phoneme_type"], "pinyin")

    def test_checks_a_config_with_a_recorded_sha256(self):
        config = b'{"phoneme_type": "rules"}'
        large = {"size": len(config), "lfs": {"oid": hashlib.sha256(config).hexdigest()}}
        answers = answers_with(config) | {"found": records() | {"ku/ku.onnx.json": large}}
        with hugging_face(**answers):
            self.assertEqual(catalogue.build(OLD)["ku"]["phoneme_type"], "rules")
        other = answers | {"config": config.replace(b"rules", b"RULES")}
        self.assert_refused("ku/ku.onnx.json: the SHA-256 differs", **other)

    def test_follows_the_pages_of_the_file_list_on_the_same_host_only(self):
        pages = [(b'[{"type":"file","path":"a"}]', f"{catalogue.HOST}/api/2"), (b"[]", "")]
        with mock.patch.object(catalogue, "fetch", side_effect=pages) as fetch:
            self.assertEqual(list(catalogue.file_records(OLD)), ["a"])
            self.assertEqual(fetch.call_count, 2)
        elsewhere = [(b"[]", "https://example.org/api/2")]
        with (
            mock.patch.object(catalogue, "fetch", side_effect=elsewhere),
            self.assertRaisesRegex(catalogue.CatalogueError, "another host"),
        ):
            catalogue.file_records(OLD)


class Check(unittest.TestCase):
    def test_accepts_a_built_list(self):
        self.assertEqual(problems(pinned()), [])

    def changed_file(self, path, entry):
        voices = pinned()
        files = voices["ku"]["files"]
        files[path] = files.pop(f"{OLD}/ku/ku.onnx") | entry
        return problems(voices)

    def test_reports_each_bad_file(self):
        good = f"{OLD}/ku/ku.onnx"
        cases = {
            "the path does not start with a revision": ("main/ku/ku.onnx", {}),
            "the path is not safe": (f"{OLD}/../ku.onnx", {}),
            "the size is missing": (good, {"size_bytes": 0}),
            "the SHA-256 is missing": (good, {"sha256_digest": None}),
        }
        for problem, (path, entry) in cases.items():
            with self.subTest(problem):
                self.assertEqual(self.changed_file(path, entry), [f"{path}: {problem}"])

    def test_reports_a_second_revision(self):
        found = self.changed_file(f"{NEW}/ku/ku.onnx", {})
        self.assertEqual(found, ["the paths name more than one revision"])

    def test_reports_a_wrong_inner_key_and_a_voice_without_files(self):
        voices = pinned()
        voices["ku"]["key"] = "tr"
        self.assertEqual(problems(voices), ["ku: the inner key differs"])
        voices = pinned()
        voices["ku"]["files"] = {}
        self.assertEqual(problems(voices), ["ku: the model or its config is missing"])

    def test_reports_a_missing_or_invalid_phoneme_type(self):
        for value in [None, *INVALID_PHONEME_TYPES]:
            with self.subTest(value):
                voices = pinned()
                voices["ku"]["phoneme_type"] = value
                self.assertEqual(problems(voices), ["ku: the phoneme type is missing or not valid"])
        voices = pinned()
        voices["ku"].pop("phoneme_type", None)
        self.assertEqual(problems(voices), ["ku: the phoneme type is missing or not valid"])

    def test_accepts_every_allowed_phoneme_type_character(self):
        for value in ["a" * 32, "x_1-y"]:
            with self.subTest(value):
                voices = pinned()
                voices["ku"]["phoneme_type"] = value
                self.assertEqual(problems(voices), [])

    def test_reports_names_that_differ_only_in_case(self):
        voices = pinned()
        files = voices["ku"]["files"]
        files[f"{OLD}/other/KU.onnx"] = dict(files[f"{OLD}/ku/ku.onnx"])
        self.assertEqual(problems(voices), ["ku: two files have the same name"])

    def test_reports_an_empty_or_too_large_list(self):
        self.assertEqual(problems({}), ["the list has no voices"])
        too_large = b" " * (catalogue.MAX_LIST_BYTES + 1)
        self.assertEqual(
            catalogue.problems(too_large), ["the list is 4194305 bytes; the limit is 4194304"]
        )

    def test_segment_limits_match_dengjen(self):
        for segment in ["ku_TR-x+1.onnx", "tugão", "MODEL_CARD", "a" * 255, "COM0", "console"]:
            self.assertTrue(catalogue.segment_ok(segment), segment)
        for segment in ["", ".", "..", ".a", "a.", "a b", "a\\b", "a²", "a" * 256, "con", "LPT9.x"]:
            self.assertFalse(catalogue.segment_ok(segment), segment)

    def test_source_comparison_names_the_voice_that_differs(self):
        voices = pinned()
        with hugging_face():
            self.assertEqual(catalogue.source_problems(catalogue.encode(voices)), [])
            forged = copy.deepcopy(voices)
            forged["ku"]["files"][f"{OLD}/ku/ku.onnx"]["sha256_digest"] = "d" * 64
            self.assertEqual(
                catalogue.source_problems(catalogue.encode(forged)),
                [f"ku: differs from Hugging Face at {OLD}"],
            )


class Update(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.list, self.summary = Path(folder.name) / "voices.json", Path(folder.name) / "s.md"
        self.list.write_bytes(catalogue.encode(pinned()))
        replaced = mock.patch.object(catalogue, "LIST_PATH", self.list)
        replaced.start()
        self.addCleanup(replaced.stop)

    def update(self, **answers):
        with hugging_face(**answers), contextlib.redirect_stdout(io.StringIO()):
            catalogue.update(self.summary)

    def test_keeps_the_pinned_list_when_no_voice_changed(self):
        before = self.list.read_bytes()
        self.update()
        self.assertEqual(self.list.read_bytes(), before)
        self.assertFalse(self.summary.exists())

    def test_moves_every_path_to_the_new_revision_when_a_voice_changed(self):
        changed = records() | {"ku/ku.onnx": {"size": 9, "lfs": {"oid": "d" * 64}}}
        self.update(found=changed)
        self.assertEqual(catalogue.revisions(json.loads(self.list.read_bytes())), {NEW})
        expected = f"Piper revision: `{NEW}`\n\n### Changed (1)\n\n- `ku`\n"
        self.assertEqual(self.summary.read_text(), expected)

    def test_rebuilds_a_list_without_phoneme_types_at_the_same_revision(self):
        with hugging_face():
            voices = catalogue.build(NEW)
        voices["ku"].pop("phoneme_type", None)
        self.list.write_bytes(catalogue.encode(voices))
        self.update()
        self.assertEqual(json.loads(self.list.read_bytes())["ku"].get("phoneme_type"), "espeak")

    def test_rebuilds_a_list_when_one_phoneme_type_is_missing_or_invalid(self):
        for value in [None, *INVALID_PHONEME_TYPES]:
            with self.subTest(value), hugging_face():
                voices = catalogue.build(NEW)
                voices["tr"] = voices["ku"] | {"phoneme_type": value}
                self.list.write_bytes(catalogue.encode(voices))
                self.update()
                self.assertEqual(json.loads(self.list.read_bytes()), catalogue.build(NEW))

    def test_keeps_a_complete_list_at_the_same_revision_without_a_rebuild(self):
        with hugging_face():
            self.list.write_bytes(catalogue.encode(catalogue.build(NEW)))
        with mock.patch.object(catalogue, "build") as build:
            self.update()
        build.assert_not_called()

    def test_lists_added_and_removed_voices(self):
        old, new = {"a": pinned()["ku"]}, {"b": pinned()["ku"]}
        self.assertEqual(
            catalogue.summary(old, new), "### Added (1)\n\n- `b`\n\n### Removed (1)\n\n- `a`\n"
        )


if __name__ == "__main__":
    unittest.main()
