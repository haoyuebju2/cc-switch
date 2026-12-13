#!/usr/bin/env bash
# Run from the trusted custom branch. No code from the incoming tree is executed here.
set -euo pipefail
repo=haoyuebju2/cc-switch
official=farion1231/cc-switch
test "$GITHUB_REPOSITORY" = "$repo"
test "$GITHUB_REF" = refs/heads/custom
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
base=$(git rev-parse HEAD)
test "$base" = "$(git rev-parse origin/custom)"
tag=$(gh api "repos/$official/releases/latest" --jq .tag_name)
[[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
version=${tag#v}
printf 'tag=%s\nversion=%s\n' "$tag" "$version" >> "$GITHUB_OUTPUT"
echo "Official release: $tag" >> "$GITHUB_STEP_SUMMARY"
# Do not treat network errors as missing releases.
published=$(gh api "repos/$repo/releases?per_page=100" --jq '.[]|select(.draft==false)|.tag_name')
if grep -Fxq "chy-$tag" <<<"$published"; then
  echo "Already released: chy-$tag"
  exit 0
fi
git fetch --no-tags "https://github.com/$official.git" "refs/tags/$tag"
source=$(git rev-parse 'FETCH_HEAD^{commit}')
git merge-base --is-ancestor origin/upstream "$source" || { echo '::error::Upstream history diverged'; exit 1; }
if [[ $GITHUB_EVENT_NAME == schedule ]] && git rev-parse -q --verify origin/integration >/dev/null &&
   git merge-base --is-ancestor "$source" origin/integration && git merge-base --is-ancestor "$base" origin/integration; then
  echo 'Already attempted. Use Run workflow to retry.' >> "$GITHUB_STEP_SUMMARY"
  exit 0
fi
if ! git merge-base --is-ancestor "$source" HEAD; then
  if ! git merge --no-edit --no-commit --no-ff "$source"; then
    git rev-parse -q --verify MERGE_HEAD >/dev/null || exit 1
  fi
  # The fork owns its automation. Never import upstream publication or secret access.
  git add -A -- .github/workflows
  git restore --source=HEAD --staged --worktree -- .github/workflows
  if [[ -n $(git ls-files -u) ]]; then
    git diff --name-only --diff-filter=U | tee -a "$GITHUB_STEP_SUMMARY"
    echo '::error::Resolve the conflicts in custom before retrying.'
    exit 1
  fi
  git commit -m "Merge official $tag into the cross-device edition"
fi
test -z "$(git status --porcelain)"
git diff --exit-code "$base" HEAD -- .github/workflows .github/chy
test "$(git show HEAD:src-tauri/tauri.conf.json | jq -r .version)" = "$version"
test "$(git show HEAD:src-tauri/tauri.conf.json | jq -r '.plugins.updater.endpoints | join(",")')" = "https://github.com/$repo/releases/latest/download/latest.json"
test "$(git show HEAD:src-tauri/tauri.conf.json | jq -r .plugins.updater.pubkey)" = "$(git show "$base":src-tauri/tauri.conf.json | jq -r .plugins.updater.pubkey)"
test -s src-tauri/src/services/usage_sync/mod.rs
test -s src/components/settings/UsageSyncSection.tsx
git push --force-with-lease origin HEAD:refs/heads/integration
printf 'commit=%s\nsource=%s\nbuild=yes\n' "$(git rev-parse HEAD)" "$source" >> "$GITHUB_OUTPUT"
