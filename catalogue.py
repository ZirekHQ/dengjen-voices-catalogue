#!/usr/bin/env python3
"""Builds and checks the voice list that Dengjen downloads.

    catalogue.py update --summary FILE   rewrite voices.json from Piper's newest revision
    catalogue.py check                   check the format, every path, digest field and phoneme type
    catalogue.py check --source          also compare every file with Hugging Face's records
"""

import argparse
import hashlib
import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOST = "https://huggingface.co"
REPO = "rhasspy/piper-voices"
LIST_PATH = Path(__file__).parent / "voices.json"

# The limits Dengjen's `dengjen-voices` crate enforces when it reads the list.
MAX_LIST_BYTES = 4 * 1024 * 1024
MAX_KEY_BYTES = 128
MAX_PATH_BYTES = 512
MAX_SEGMENT_BYTES = 255
DEVICE_NAME = re.compile(r"(CON|PRN|AUX|NUL|(COM|LPT)[1-9])", re.IGNORECASE)
REVISION = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
PHONEME_TYPE = re.compile(r"[a-z0-9_-]{1,32}")


class CatalogueError(Exception):
    """The list, or the data it is built from, is not acceptable."""


# Hugging Face


def fetch(url: str) -> tuple[bytes, str]:
    """The body of `url` and the address of the next page, or an empty string."""
    with urllib.request.urlopen(url, timeout=60) as response:
        link = re.search(r'<([^>]+)>;\s*rel="next"', response.headers.get("Link") or "")
        return response.read(), link.group(1) if link else ""


def newest_revision() -> str:
    revision = json.loads(fetch(f"{HOST}/api/models/{REPO}")[0])["sha"]
    if not REVISION.fullmatch(revision):
        raise CatalogueError(f"Hugging Face returned a bad revision: {revision!r}")
    return revision


def file_records(revision: str) -> dict[str, dict]:
    """Hugging Face's record of every file in the repository at `revision`, by path."""
    records, url = {}, f"{HOST}/api/models/{REPO}/tree/{revision}?recursive=true"
    while url:
        if not url.startswith(f"{HOST}/api/"):
            raise CatalogueError(f"the next page is on another host: {url}")
        body, url = fetch(url)
        records |= {r["path"]: r for r in json.loads(body) if r["type"] == "file"}
    return records


def download(revision: str, path: str) -> bytes:
    return fetch(f"{HOST}/{REPO}/resolve/{revision}/{urllib.parse.quote(path)}")[0]


# Build


def small_file(revision: str, path: str, expected: dict) -> bytes:
    """Downloads a file that has no SHA-256 record and checks it against Piper's list."""
    body = download(revision, path)
    if len(body) != expected["size_bytes"]:
        raise CatalogueError(f"{path}: the downloaded size differs from Piper's list")
    if hashlib.md5(body, usedforsecurity=False).hexdigest() != expected["md5_digest"]:
        raise CatalogueError(f"{path}: the MD5 differs from Piper's list")
    return body


def large_config(revision: str, path: str, digest: str) -> bytes:
    """Downloads a config that has a SHA-256 record and checks it against that record."""
    body = download(revision, path)
    if hashlib.sha256(body).hexdigest() != digest:
        raise CatalogueError(f"{path}: the SHA-256 differs from Hugging Face's record")
    return body


def phoneme_type(path: str, body: bytes) -> str:
    """The phoneme type that a voice's config names, or `espeak` when it names none."""
    try:
        config = json.loads(body)
    except (ValueError, RecursionError):
        config = None
    if not isinstance(config, dict):
        raise CatalogueError(f"{path}: the config is not a JSON object")
    value = config.get("phoneme_type")
    if value is None:
        return "espeak"
    if not phoneme_type_ok(value):
        raise CatalogueError(f"{path}: the phoneme type is not valid: {value!r}")
    return value


def pinned_file(revision: str, path: str, expected: dict, records: dict) -> tuple[dict, str]:
    """The file's list entry, and a config's phoneme type or an empty string."""
    record = records.get(path)
    if record is None:
        raise CatalogueError(f"{path}: in Piper's list but not in the repository")
    if record["size"] != expected["size_bytes"]:
        raise CatalogueError(f"{path}: the recorded size differs from Piper's list")
    is_config = path.endswith(".onnx.json")
    if large := record.get("lfs"):
        digest = large["oid"]
        body = large_config(revision, path, digest) if is_config else b""
    else:
        body = small_file(revision, path, expected)
        digest = hashlib.sha256(body).hexdigest()
    entry = {"size_bytes": expected["size_bytes"], "sha256_digest": digest}
    return entry, phoneme_type(path, body) if is_config else ""


def pinned_voice(revision: str, key: str, voice: dict, by_path: dict) -> dict:
    """The voice with pinned files, and with the phoneme type when it has a config."""
    files = {f"{revision}/{path}": by_path[path][0] for path in voice["files"]}
    types = [by_path[p][1] for p in voice["files"] if p.rsplit("/", 1)[-1] == f"{key}.onnx.json"]
    return voice | {"files": files} | ({"phoneme_type": types[0]} if types else {})


def build(revision: str) -> dict:
    """Piper's list at `revision`, with revisions, SHA-256 digests and phoneme types."""
    piper = json.loads(download(revision, "voices.json"))
    records = file_records(revision)
    files = {path: entry for voice in piper.values() for path, entry in voice["files"].items()}
    with ThreadPoolExecutor(max_workers=8) as pool:
        pinned = pool.map(lambda item: pinned_file(revision, *item, records), files.items())
        by_path = dict(zip(files, pinned, strict=True))
    return {key: pinned_voice(revision, key, voice, by_path) for key, voice in piper.items()}


def encode(voices: dict) -> bytes:
    return (json.dumps(voices, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode()


# Check


def phoneme_type_ok(value: object) -> bool:
    return isinstance(value, str) and PHONEME_TYPE.fullmatch(value) is not None


def segment_ok(segment: str) -> bool:
    return (
        0 < len(segment.encode()) <= MAX_SEGMENT_BYTES
        and segment[0] != "."
        and segment[-1] != "."
        and all((c.isalnum() if c.isascii() else c.isalpha()) or c in "_.+-" for c in segment)
        and not DEVICE_NAME.fullmatch(segment.split(".")[0])
    )


def file_problems(path: str, entry: dict) -> list[str]:
    revision, _, rest = path.partition("/")
    size = entry.get("size_bytes")
    checks = {
        "the path does not start with a revision": REVISION.fullmatch(revision),
        "the path is not safe": len(path.encode()) <= MAX_PATH_BYTES
        and all(map(segment_ok, rest.split("/"))),
        "the size is missing": type(size) is int and size > 0,
        "the SHA-256 is missing": SHA256.fullmatch(str(entry.get("sha256_digest"))),
    }
    return [f"{path}: {problem}" for problem, passed in checks.items() if not passed]


def voice_problems(key: str, voice: dict) -> list[str]:
    files = voice.get("files") or {}
    names = [path.rsplit("/", 1)[-1] for path in files]
    checks = {
        "the key is not safe": segment_ok(key) and len(key.encode()) <= MAX_KEY_BYTES,
        "the inner key differs": voice.get("key") == key,
        "the model or its config is missing": {f"{key}.onnx", f"{key}.onnx.json"} <= set(names),
        "two files have the same name": len({n.lower() for n in names}) == len(names),
        "the phoneme type is missing or not valid": phoneme_type_ok(voice.get("phoneme_type")),
    }
    found = [f"{key}: {problem}" for problem, passed in checks.items() if not passed]
    return found + [p for path, entry in files.items() for p in file_problems(path, entry)]


def revisions(voices: dict) -> set[str]:
    return {path.partition("/")[0] for voice in voices.values() for path in voice["files"]}


def problems(content: bytes) -> list[str]:
    """Everything that is wrong with the list, or an empty list."""
    if len(content) > MAX_LIST_BYTES:
        return [f"the list is {len(content)} bytes; the limit is {MAX_LIST_BYTES}"]
    voices = json.loads(content)
    if not voices:
        return ["the list has no voices"]
    found = [p for key, voice in voices.items() for p in voice_problems(key, voice)]
    if not found and len(revisions(voices)) != 1:
        found.append("the paths name more than one revision")
    return found


def source_problems(content: bytes) -> list[str]:
    """Whether the list equals one built again from the revision that it names."""
    voices = json.loads(content)
    (revision,) = revisions(voices)
    rebuilt = build(revision)
    differing = sorted(k for k in voices.keys() | rebuilt.keys() if voices.get(k) != rebuilt.get(k))
    return [f"{key}: differs from Hugging Face at {revision}" for key in differing]


# Update


def without_revision(voice: dict) -> dict:
    return voice | {"files": {p.partition("/")[2]: entry for p, entry in voice["files"].items()}}


def summary(old: dict, new: dict) -> str:
    """The added, changed and removed voices, or an empty string when nothing changed."""
    changed = [
        k for k in new.keys() & old.keys() if without_revision(new[k]) != without_revision(old[k])
    ]
    groups = {"Added": new.keys() - old.keys(), "Changed": changed, "Removed": old.keys() - new}
    return "\n".join(
        f"### {title} ({len(keys)})\n\n" + "\n".join(f"- `{key}`" for key in sorted(keys)) + "\n"
        for title, keys in groups.items()
        if keys
    )


def update(summary_path: Path) -> None:
    old = json.loads(LIST_PATH.read_bytes()) if LIST_PATH.exists() else {}
    revision = newest_revision()
    complete = all(phoneme_type_ok(voice.get("phoneme_type")) for voice in old.values())
    if complete and revisions(old) == {revision}:
        print(f"already at {revision}")
        return
    new = build(revision)
    changes = summary(old, new)
    if not changes:
        print(f"no voice changed between the pinned revision and {revision}")
        return
    content = encode(new)
    stop_on(problems(content))
    LIST_PATH.write_bytes(content)
    summary_path.write_text(f"Piper revision: `{revision}`\n\n{changes}", encoding="utf-8")
    print(f"updated to {revision}")


def stop_on(found: list[str]) -> None:
    if found:
        raise CatalogueError("\n".join(found))


def check(source: bool) -> None:
    content = LIST_PATH.read_bytes()
    stop_on(problems(content))
    if source:
        stop_on(source_problems(content))
    voices = json.loads(content)
    print(f"{len(voices)} voices at {', '.join(revisions(voices))}: no problems")


def main() -> int:
    parser = argparse.ArgumentParser(description="Builds and checks the voice list.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("update").add_argument("--summary", type=Path, required=True)
    commands.add_parser("check").add_argument("--source", action="store_true")
    args = parser.parse_args()
    try:
        update(args.summary) if args.command == "update" else check(args.source)
    except (CatalogueError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
