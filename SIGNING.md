# Signing the voice list

The private keys stay on the maintainer's computer and in their backup. Never put one in this repository, in a GitHub secret, in a chat or in an issue.

## Make the two keys (once)

1. Install minisign: `sudo apt install minisign`, `brew install minisign` or `scoop install minisign`.
2. Run `minisign -v` to see the version.
3. Make the folder for the private keys:

   ```sh
   mkdir -p -m 700 ~/.minisign
   ```

4. Make both keys from the root of this repository. Choose a strong password for each one.

   With version 2 or later:

   ```sh
   mkdir -p keys
   minisign -G -E -p keys/in-use.pub -s ~/.minisign/dengjen-voices-in-use.key
   minisign -G -E -p keys/spare.pub -s ~/.minisign/dengjen-voices-spare.key
   ```

   With version 0.12 or earlier, leave out `-E`.

   `-E` selects an Ed25519 key. Version 2 makes a post-quantum key without it, and the checks here run minisign 0.11, which cannot read that kind.

5. Copy `dengjen-voices-spare.key` to an offline backup, such as a USB stick in a safe place. Then remove it from the computer.
6. Back up `dengjen-voices-in-use.key` and both passwords in a password manager.
7. Commit only `keys/in-use.pub` and `keys/spare.pub`.
8. Put the second line of each `.pub` file in `SHIPPED_KEYS` in `crates/voices/src/signature.rs` of the Dengjen repository, the key in use first.

## Sign a list

1. Check out the branch of the update pull request.
2. Read the diff. Check that the added and removed voices match what Piper published.
3. Compare the list with Hugging Face from your own computer:

   ```sh
   python3 catalogue.py check --source
   ```

4. Sign it. The command asks for the password:

   ```sh
   minisign -S -s ~/.minisign/dengjen-voices-in-use.key -m voices.json -x voices.json.minisig \
     -t "version:$(date -u +%Y%m%d%H%M%S)"
   ```

   `-t` gives the list its version, which is the current time. Dengjen refuses a list with a lower version than the one it has, and a list without a version. Never type a date in the future: every later list needs a higher version. Do not add `-l`: Dengjen refuses that older kind of signature.

5. Verify, then push only the signature:

   ```sh
   git fetch origin
   ./verify-signature.sh origin/main
   git add voices.json.minisig
   git commit -m "chore: sign the voice list NO_ISSUE"
   git push
   ```

6. Merge the pull request when the check passes.

## When a key is lost or stolen

- **Lost key in use**: sign with the spare key. Released Dengjen versions accept it. Make a new spare key and ship it in the next Dengjen release.
- **Stolen key**: released Dengjen versions keep accepting it. Make a new key, release Dengjen without the stolen key, and tell users to update. The thief also needs write access to this repository to reach users.
