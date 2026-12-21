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
upstream=${tag#v}
echo "Official release: $tag" >> "$GITHUB_STEP_SUMMARY"
# Check all published tags. A workflow retry on the same commit is a no-op.
published=$(gh api --paginate "repos/$repo/releases?per_page=100" --jq '.[]|select(.draft==false)|.tag_name')
last=0
while IFS= read -r name; do
  [[ $name == "chy-$tag."* ]] || continue
  n=${name#"chy-$tag."}
  [[ $n =~ ^[1-9][0-9]{0,4}$ ]] || continue
  if (( n > last )); then last=$n; fi
done <<<"$published"
if (( last > 0 )); then
  previous=$(git rev-parse "refs/tags/chy-$tag.$last^{commit}")
  if [[ $previous == "$base" ]]; then
    echo "Already released: chy-$tag.$last"
    exit 0
  fi
  git merge-base --is-ancestor "$previous" "$base"
  if git diff --quiet "$previous" "$base" -- . ':(exclude).github' ':(exclude)CHY.md' ':(exclude)README.md' ':(exclude)README_ZH.md' ':(exclude)src-tauri/src/services/usage_sync/tests_http.rs'; then
    echo "No application changes since chy-$tag.$last"
    exit 0
  fi
fi
revision=$((last + 1))
(( revision <= 65535 ))
version=$upstream.$revision
printf 'tag=%s\nversion=%s\nsemver=%s\n' "$tag" "$version" "$upstream+$revision" >> "$GITHUB_OUTPUT"
echo "CHY version: $version" >> "$GITHUB_STEP_SUMMARY"
git fetch --no-tags "https://github.com/$official.git" "refs/tags/$tag"
source=$(git rev-parse 'FETCH_HEAD^{commit}')
git merge-base --is-ancestor origin/upstream "$source" || { echo '::error::Upstream history diverged'; exit 1; }
# The upstream mirror can lag if GitHub rejects an upstream workflow change.
# The second parent of our last official merge is the source actually integrated.
last_merge=$(git log -1 --first-parent --merges --format=%H --grep='^Merge official v[0-9]' "$base")
if [[ -n $last_merge ]]; then
  git merge-base --is-ancestor "$last_merge^2" "$source" || { echo '::error::Official source predates or diverges from the last merge'; exit 1; }
fi
candidate=$(git rev-parse -q --verify origin/integration || true)
if [[ -n $candidate ]] && git merge-base --is-ancestor "$source" "$candidate" &&
   { git merge-base --is-ancestor "$base" "$candidate" ||
     { git merge-base --is-ancestor "$candidate" "$base" &&
       git diff --quiet "$candidate" "$base" -- . ':(exclude).github/workflows/chy.yml' ':(exclude).github/chy' ':(exclude)CHY.md' ':(exclude)README.md' ':(exclude)README_ZH.md'; }; }; then
  # A failed release may already have advanced custom and release. Look for
  # the tested binary before the scheduled-run duplicate-build guard.
  recovery=$(python3 -B .github/chy/delivery.py recover "$version" "$candidate")
  if [[ $recovery == reuse:* ]]; then
    IFS=: read -r _ run artifact <<<"$recovery"
    printf 'commit=%s\nsource=%s\nbuild=reuse\nreuse_run=%s\nreuse_id=%s\n' \
      "$candidate" "$source" "$run" "$artifact" >> "$GITHUB_OUTPUT"
    echo "Resume tested $version from run $run, artifact $artifact." >> "$GITHUB_STEP_SUMMARY"
    exit 0
  fi
  if [[ $GITHUB_EVENT_NAME == schedule && $recovery != expired ]]; then
    echo 'No eligible tested package. Check the failed job before rebuilding.' >> "$GITHUB_STEP_SUMMARY"
    exit 0
  fi
elif (( last > 0 )) && [[ $GITHUB_EVENT_NAME == schedule ]]; then
  echo 'New custom revisions require a manual run.'
  exit 0
fi
if ! git merge-base --is-ancestor "$source" HEAD; then
  if ! git merge --no-edit --no-commit --no-ff "$source"; then
    git rev-parse -q --verify MERGE_HEAD >/dev/null || exit 1
  fi
  # Keep the fork's release channel, landing page and setup guide on every merge.
  git add -A -- .github/workflows
  git restore --source=HEAD --staged --worktree -- .github/workflows README.md README_ZH.md
  if git ls-files -u -- src-tauri/src/services/usage_stats.rs | grep -q .; then
    git show "$base:.github/chy/merge_usage.py" | python3 -I -B - | tee -a "$GITHUB_STEP_SUMMARY"
  fi
  if [[ $(git diff --name-only --diff-filter=U) == src-tauri/Cargo.lock ]]; then
    # Only run the trusted resolver, never code from the incoming tree.
    git show "$base:.github/chy/merge_lock.py" | python3 -I -B - | tee -a "$GITHUB_STEP_SUMMARY"
  fi
  if [[ -n $(git ls-files -u) ]]; then
    git diff --name-only --diff-filter=U | tee -a "$GITHUB_STEP_SUMMARY"
    echo '::error::Resolve the conflicts in custom before retrying.'
    exit 1
  fi
  git commit -m "Merge official $tag into the cross-device edition"
fi
test -z "$(git status --porcelain)"
git diff --exit-code "$base" HEAD -- .github/workflows .github/chy README.md README_ZH.md
test "$(git show HEAD:src-tauri/tauri.conf.json | jq -r .version)" = "$upstream"
test "$(git show HEAD:src-tauri/tauri.conf.json | jq -r '.plugins.updater.endpoints | join(",")')" = "https://github.com/$repo/releases/latest/download/latest.json"
test "$(git show HEAD:src-tauri/tauri.conf.json | jq -r .plugins.updater.pubkey)" = "$(git show "$base":src-tauri/tauri.conf.json | jq -r .plugins.updater.pubkey)"
test -s src-tauri/src/services/usage_sync/mod.rs
test -s src/components/settings/UsageSyncSection.tsx
git push --force-with-lease origin HEAD:refs/heads/integration
printf 'commit=%s\nsource=%s\nbuild=yes\n' "$(git rev-parse HEAD)" "$source" >> "$GITHUB_OUTPUT"
