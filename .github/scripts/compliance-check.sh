#!/usr/bin/env bash
# Server-side compliance check: runs in CI against every commit in the push/PR range.
# Enforces the same rules as the local pre-commit hooks, so a clone that skips the
# local hook (or never configures core.hooksPath) is still caught on GitHub.
set -uo pipefail
RANGE="$1"
FAIL=0

for SHA in $(git rev-list "$RANGE"); do
  MSG=$(git log -1 --format=%B "$SHA")
  AUTHOR=$(git log -1 --format='%an' "$SHA")

  STATUS=$(echo "$MSG" | grep -oiE 'STATUS:[[:space:]]*(PASS|PARTIAL|BLOCKED)' | grep -oiE 'PASS|PARTIAL|BLOCKED' | tr '[:lower:]' '[:upper:]' | head -1)

  if [ -z "$STATUS" ]; then
    echo "::error::Commit $SHA missing a STATUS: PASS|PARTIAL|BLOCKED line"
    FAIL=1
    continue
  fi

  if [ "$STATUS" = "PASS" ]; then
    if ! echo "$MSG" | grep -qiE '^Evidence:'; then
      echo "::error::Commit $SHA claims STATUS: PASS with no Evidence: line"
      FAIL=1
    fi
    if echo "$AUTHOR" | grep -qiE 'claude|chatgpt|gpt|deepseek|icarus|^sol$|agent'; then
      if ! echo "$MSG" | grep -qiE '^Verified-by:'; then
        echo "::error::Commit $SHA: agent-authored PASS claim with no Verified-by: line naming an independent verifier"
        FAIL=1
      fi
    fi
  fi

  # Secrets scan on this commit's own diff
  PATTERNS='(AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|xox[baprs]-[0-9A-Za-z-]+|-----BEGIN (RSA|EC|OPENSSH|PGP) PRIVATE KEY-----|sk-[A-Za-z0-9]{20,})'
  HITS=$(git show "$SHA" -U0 2>/dev/null | grep -nEi "$PATTERNS" || true)
  if [ -n "$HITS" ]; then
    echo "::error::Commit $SHA: possible secret/credential detected in diff"
    echo "$HITS"
    FAIL=1
  fi

  # Protected/production path check. There is no local .commit-authorized file on
  # a CI runner, so the server-side check requires an explicit Authorized-by: line
  # in the commit message instead.
  FILES=$(git show --name-only --format="" "$SHA" 2>/dev/null || true)
  PROTECTED_REGEX='(^|/)(prod|production)(/|\.|$)|\.env$|secrets\.'
  for f in $FILES; do
    if echo "$f" | grep -qiE "$PROTECTED_REGEX"; then
      if ! echo "$MSG" | grep -qiE '^Authorized-by:'; then
        echo "::error::Commit $SHA touches protected path '$f' with no Authorized-by: line"
        FAIL=1
      fi
    fi
  done
done

exit $FAIL
