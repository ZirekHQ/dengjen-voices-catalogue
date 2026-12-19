#!/usr/bin/env bash
# Succeeds when voices.json.minisig is a signature of voices.json by one of the two public keys
# and its trusted comment is "version:N". With a git commit as argument, a signature that differs
# from the one in that commit also needs a higher N.
set -euo pipefail
cd "$(dirname "$0")"

# No more than 18 digits, which fits in bash arithmetic.
pattern='^version:([1-9][0-9]{0,17})$'

for file in voices.json voices.json.minisig keys/in-use.pub keys/spare.pub; do
  if [[ ! -f "$file" ]]; then
    echo "error: $file is missing" >&2
    exit 1
  fi
done

# "RU" starts every signature that hashes the list first. Dengjen refuses the kind that -l makes.
if [[ "$(sed -n 2p voices.json.minisig)" != RU* ]]; then
  echo "error: voices.json.minisig is not a hashed signature; sign the list again without -l" >&2
  exit 1
fi

signed_by=""
for key in keys/in-use.pub keys/spare.pub; do
  if comment=$(minisign -V -Q -p "$key" -m voices.json -x voices.json.minisig 2>/dev/null); then
    signed_by=$key
    break
  fi
done

if [[ -z "$signed_by" ]]; then
  echo "error: voices.json.minisig does not match voices.json; sign the list again" >&2
  exit 1
fi
if [[ ! "$comment" =~ $pattern ]]; then
  echo "error: the trusted comment is \"$comment\", not \"version:N\"; sign the list again" >&2
  exit 1
fi
version=${BASH_REMATCH[1]}

if [[ $# -gt 0 ]]; then
  base=$(git rev-parse --verify --quiet --end-of-options "$1^{commit}") || {
    echo "error: $1 is not a commit" >&2
    exit 1
  }
  found=$(git ls-tree --name-only "$base" -- voices.json.minisig)
  if [[ -n "$found" ]] && ! git show "$base:voices.json.minisig" | cmp --silent - voices.json.minisig; then
    earlier=$(git show "$base:voices.json.minisig" | sed -n 's/^trusted comment: //p')
    if [[ ! "$earlier" =~ $pattern ]]; then
      echo "error: the signature in $1 has no version" >&2
      exit 1
    fi
    if ((version <= BASH_REMATCH[1])); then
      echo "error: version $version is not higher than ${BASH_REMATCH[1]} in $1; sign the list again" >&2
      exit 1
    fi
  fi
fi

echo "voices.json has version $version and is signed with $signed_by"
