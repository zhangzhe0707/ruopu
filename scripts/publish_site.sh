#!/usr/bin/env bash
# 把 site/ 发布到 gh-pages 分支；GitHub Pages 用「Deploy from a branch」直接托管该分支。
#
# 为什么不依赖 Actions 部署：静态站点不需要等待 runner 就能上线，Actions 只是自动同步的可选路径。
# 用法：bash scripts/publish_site.sh [远端名或 URL，默认 origin]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE="${1:-origin}"
if ! URL="$(git -C "$ROOT" remote get-url "$REMOTE" 2>/dev/null)"; then
  URL="$REMOTE"
fi
AUTHOR_NAME="$(git -C "$ROOT" log -1 --format=%an)"
AUTHOR_EMAIL="$(git -C "$ROOT" log -1 --format=%ae)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

cp -R "$ROOT/site/." "$WORK/"
cd "$WORK"
git init -q -b gh-pages
git add -A
GIT_AUTHOR_NAME="$AUTHOR_NAME" GIT_AUTHOR_EMAIL="$AUTHOR_EMAIL" \
GIT_COMMITTER_NAME="$AUTHOR_NAME" GIT_COMMITTER_EMAIL="$AUTHOR_EMAIL" \
  git commit -qm "Publish site"
git push -q -f "$URL" gh-pages
echo "已发布 site/ → gh-pages"
