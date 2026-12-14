#!/usr/bin/env bash
set -euo pipefail
repo=haoyuebju2/cc-switch
test "$GITHUB_REPOSITORY" = "$repo"
test "$GITHUB_REF" = refs/heads/custom
test "$GITHUB_SHA" = "$(git rev-parse origin/custom)"
test "$CANDIDATE" = "$(git rev-parse origin/integration)"
git merge-base --is-ancestor "$GITHUB_SHA" "$CANDIDATE"
git merge-base --is-ancestor "$SOURCE_COMMIT" "$CANDIDATE"
UPSTREAM=${VERSION%.*}
test "$SEMVER" = "$UPSTREAM+${VERSION##*.}"
tag=chy-v$VERSION
file=CC-Switch-CHY-$VERSION-x64.msi
url="https://github.com/$repo/releases/download/$tag/$file"
test -s "out/$file.sig"
(
  cd out
  sha256sum "$file" > SHA256SUMS.txt
  jq -n --arg version "$SEMVER" --arg display "$VERSION" --arg url "$url" --arg sig "$(cat "$file.sig")" \
    --arg date "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    '{version:$version,notes:("CC Switch CHY "+$display+" · Windows x64 · 跨设备用量同步"),pub_date:$date, platforms:{"windows-x86_64":{url:$url,signature:$sig}}}' > latest.json
)
# Only promote the exact tested commit. Stale runs cannot overwrite newer work.
git push --atomic origin "$CANDIDATE:refs/heads/custom" "$CANDIDATE:refs/heads/release"
if ! git push origin "$SOURCE_COMMIT:refs/heads/upstream"; then
  echo '::warning::Upstream pointer could not be advanced. The merged source is recorded in the release.'
fi
notes="基于 farion1231/cc-switch v$UPSTREAM 的个人定制版，第四段为本次定制修订号。仅 Windows x64。跨设备用量支持双向、仅上传和仅下载，可分别设置上传及下载间隔，也可在打开用量页时下载。用量页可手动同步，设置里可查看本机本月用量文件传输流量。详见 [使用说明](https://github.com/haoyuebju2/cc-switch/blob/$CANDIDATE/CHY.md)。首次安装前请退出 CC Switch 并备份数据目录。签名用于应用内更新验证，不是 Windows 代码签名。上游提交 $SOURCE_COMMIT，定制提交 $CANDIDATE。"
if gh release view "$tag" --json isDraft,targetCommitish --jq 'select(.isDraft==true)|.targetCommitish' | grep -Fxq "$CANDIDATE"; then
  gh release upload "$tag" "out/$file" "out/$file.sig" out/latest.json out/SHA256SUMS.txt --clobber
else
  gh release create "$tag" "out/$file" "out/$file.sig" out/latest.json out/SHA256SUMS.txt --target "$CANDIDATE" --title "CC Switch CHY $VERSION" --notes "$notes" --draft
fi
gh release edit "$tag" --draft=false --latest
echo "https://github.com/$repo/releases/tag/$tag" >> "$GITHUB_STEP_SUMMARY"
