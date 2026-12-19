# Dengjen voice catalogue

The signed list of [Piper voices](https://huggingface.co/rhasspy/piper-voices) that
[Dengjen](https://github.com/ZirekHQ/dengjen) downloads.

**Status: not in use yet.** The public keys, the signature and the first release do not exist yet, and no
released Dengjen version reads this list. The rest of this page describes how it works after that.

Dengjen reads the list from the latest release:

- `voices.json`: Piper's list with two changes. Each file path starts with the `piper-voices` revision it was read at, and each file has a SHA-256 digest instead of an MD5 digest.
- `voices.json.minisig`: the [minisign](https://jedisct1.github.io/minisign/) signature of `voices.json`.

Dengjen accepts the list only when one of two public keys signed it. `keys/` holds the same two keys.

## How the list changes

1. `update.yaml` runs every Monday. When a voice changed, it opens a pull request that names the added, changed and removed voices.
2. The maintainer checks and signs the list on their own computer. See [`SIGNING.md`](SIGNING.md).
3. `check.yaml` builds the list again from Hugging Face, compares it, and verifies the signature and its version.
4. The merge starts `publish.yaml`, which publishes both files as the latest release.

## Commands

```sh
python3 catalogue.py check            # format, paths and digest fields
python3 catalogue.py check --source   # also compare with Hugging Face
python3 -m unittest                   # tests of the script
./verify-signature.sh                 # needs minisign
```

The scripts need Python 3.12 or later and no packages.

## What the list proves

- A small file was downloaded, checked against the size and MD5 in Piper's list, and hashed.
- A model's SHA-256 comes from Hugging Face's file record. Its size is checked against Piper's list. Its content is not downloaded.
- The signature holds a version that goes up with every list. Dengjen refuses a list older than the one it has.
- The first download has nothing to compare with. Someone who controls the download can then serve an older signed list. They can also hold back a new list. They cannot change a file.

## Licence

- The scripts and documents are under [MPL-2.0](LICENSE).
- `voices.json` is under the [MIT licence](LICENSE-voices). It comes from Piper's list. The `piper-voices` repository declares MIT without a notice, so the file holds the notice of the Piper project.
- Each voice has its own licence. The list does not change it: read the voice's `MODEL_CARD`.

## Repository settings

- Settings, Actions, General: allow GitHub Actions to create pull requests.
- Branch rule for `main`: require a pull request and the `check` status check. Block force pushes.
- Do not store a private key in this repository or in its secrets.
