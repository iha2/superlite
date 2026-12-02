#!/usr/bin/env bash
#
# release-branch.sh - build the trimmed install tree and commit it to the `release` branch.
#
# Usage:
#   release-branch.sh [--ref <rev>] [--tag <vX.Y.Z>] [--out <dir>] [--push]
#
# The tree is `git archive <rev>`, so .gitattributes `export-ignore` lines decide what is
# left out (bench, tests, plans, CI). The commit goes on top of origin/release when it exists,
# so the branch history stays linear and installs can pin any past release by sha.
# Without --push it only builds and checks the tree and prints the commit it would push.
#
set -euo pipefail

REF=HEAD TAG="" OUT="" PUSH=0 BRANCH=release
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ref) REF="$2"; shift 2 ;;
    --tag) TAG="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --push) PUSH=1; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

cd "$(git rev-parse --show-toplevel)"
SHA=$(git rev-parse --verify "$REF^{commit}")
VERSION=$(git show "$SHA:package.json" | sed -n 's/^  "version": "\([^"]*\)".*/\1/p' | head -1)
[[ -n "$VERSION" ]] || { echo "error: no version in package.json at $SHA" >&2; exit 1; }
if [[ -n "$TAG" && "$TAG" != "v$VERSION" ]]; then
  echo "error: tag $TAG does not match package.json version $VERSION" >&2; exit 1
fi

[[ -n "$OUT" ]] || OUT=$(mktemp -d)
mkdir -p "$OUT"
[[ -z "$(ls -A "$OUT")" ]] || { echo "error: $OUT is not empty" >&2; exit 1; }
git archive "$SHA" | tar -x -C "$OUT"

fail=0
for p in bench tests docs/plans docs/specs .github scripts uv.lock; do
  [[ ! -e "$OUT/$p" ]] || { echo "error: $p is in the release tree" >&2; fail=1; }
done
for p in .claude-plugin/plugin.json hooks skills/swarm/scripts/superlite-cli package.json docs/mvp-flow.md; do
  [[ -e "$OUT/$p" ]] || { echo "error: $p is missing from the release tree" >&2; fail=1; }
done
[[ $fail -eq 0 ]] || exit 1
bash "$OUT/skills/swarm/scripts/superlite-cli" plan_tools --help >/dev/null 2>&1 \
  || { echo "error: superlite-cli plan_tools --help failed in the release tree" >&2; exit 1; }

PARENT=""
if git fetch --quiet origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" 2>/dev/null; then
  PARENT=$(git rev-parse "refs/remotes/origin/$BRANCH")
fi

IDX=$(mktemp)
rm -f "$IDX"
GIT_INDEX_FILE="$IDX" git --work-tree="$OUT" add -A .
TREE=$(GIT_INDEX_FILE="$IDX" git write-tree)
rm -f "$IDX"

if [[ -n "$PARENT" && "$(git rev-parse "$PARENT^{tree}")" == "$TREE" ]]; then
  echo "release: unchanged at $PARENT (v$VERSION)"; exit 0
fi
MSG="release v$VERSION (from $SHA)"
COMMIT=$(git commit-tree "$TREE" ${PARENT:+-p "$PARENT"} -m "$MSG")

echo "release: $COMMIT v$VERSION files=$(find "$OUT" -type f | wc -l | tr -d ' ') size=$(du -sh "$OUT" | cut -f1) tree=$OUT"
if [[ $PUSH -eq 1 ]]; then
  git push origin "$COMMIT:refs/heads/$BRANCH"
  echo "pushed: $BRANCH -> $COMMIT"
else
  echo "dry run: push with  git push origin $COMMIT:refs/heads/$BRANCH"
fi
