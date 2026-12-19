#!/usr/bin/env bash
# Publishes voices.json and its signature as the latest release. Safe to run again.
# Needs GH_TOKEN, GITHUB_REPOSITORY, GITHUB_SHA and BEFORE, the commit that main had before the push.
set -euo pipefail
cd "$(dirname "$0")"

# BEFORE is all zeros for the first push to main.
if [[ "$BEFORE" =~ ^0+$ ]]; then
  ./verify-signature.sh
else
  ./verify-signature.sh "$BEFORE"
fi

tag="voices-${GITHUB_SHA:0:12}"

# A run that is repeated after a newer merge must not make the older list the latest one.
git fetch --quiet origin +refs/heads/main:refs/remotes/origin/main
if ! git diff --quiet origin/main -- voices.json voices.json.minisig; then
  echo "error: main has a newer list than this commit; nothing is published" >&2
  exit 1
fi

# The list also holds drafts, which an interrupted run leaves behind.
releases=$(gh api --paginate "repos/$GITHUB_REPOSITORY/releases" \
  --jq ".[] | select(.tag_name == \"$tag\") | \"\(.id) \(.draft)\"")

while read -r id draft; do
  if [[ "$draft" == false ]]; then
    echo "$tag is already published"
    exit 0
  elif [[ "$draft" == true ]]; then
    gh api --method DELETE "repos/$GITHUB_REPOSITORY/releases/$id"
  fi
done <<<"$releases"

revision=$(python3 -c 'import json; print(next(iter(next(iter(json.load(open("voices.json")).values()))["files"])).split("/")[0])')

# The draft hides the release until both files are uploaded.
gh release create "$tag" voices.json voices.json.minisig --repo "$GITHUB_REPOSITORY" --draft \
  --target "$GITHUB_SHA" --title "$tag" --notes "Piper revision: \`$revision\`"
gh release edit "$tag" --repo "$GITHUB_REPOSITORY" --draft=false --latest
echo "published $tag"
