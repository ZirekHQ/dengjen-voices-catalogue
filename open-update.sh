#!/usr/bin/env bash
# Opens a pull request when Piper's voices changed. Does nothing while an earlier one is open,
# because a push to its branch would invalidate a signature that is already there.
# Needs GH_TOKEN and GITHUB_REPOSITORY.
set -euo pipefail
cd "$(dirname "$0")"

open=$(gh pr list --repo "$GITHUB_REPOSITORY" --state open --label voice-update --json url --jq '.[].url')
if [[ -n "$open" ]]; then
  echo "an update is already open: $open"
  exit 0
fi

summary=$(mktemp)
python3 catalogue.py update --summary "$summary"
if [[ ! -s "$summary" ]]; then
  exit 0
fi

branch="chore/NO_ISSUE_update_voices_$(date -u +%Y%m%d%H%M%S)"
{
  cat "$summary"
  printf '\nSign the list as SIGNING.md says, then push the signature to %s.\n' "$branch"
  printf 'The checks start with that push.\n'
} >"$summary.body"

git switch --quiet --create "$branch"
git add voices.json
git -c user.name='github-actions[bot]' \
  -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
  commit --quiet --message 'chore: update the voice list NO_ISSUE'
git push --quiet origin "$branch"
gh label create voice-update --repo "$GITHUB_REPOSITORY" --force \
  --description 'Opened by the weekly voice update' --color 1d76db
gh pr create --repo "$GITHUB_REPOSITORY" --base main --head "$branch" --label voice-update \
  --title 'chore: update the voice list NO_ISSUE' --body-file "$summary.body"
