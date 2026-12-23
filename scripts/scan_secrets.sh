#!/usr/bin/env bash
# Fail if files that Git would publish contain credentials or private assessment terms.
# Private terms (company name, key figures) are read from private/terms.txt, which is gitignored; one per line.
set -euo pipefail
cd "$(dirname "$0")/.."
files=()
while IFS= read -r f; do [[ -f "$f" ]] && files+=("$f"); done < <(git ls-files -co --exclude-standard \
  | grep -vE '(^|/)(package-lock\.json|uv\.lock|\.terraform\.lock\.hcl)$|\.(png|jpg|pdf|zip|ico|woff2?)$' || true)
[[ ${#files[@]} -eq 0 ]] && { echo "secrets scan: no files"; exit 0; }
patterns='AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|-----BEGIN ([A-Z]+ )?PRIVATE KEY-----|aws_secret_access_key *= *[A-Za-z0-9/+]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}'
status=0
if grep -nIE "$patterns" "${files[@]}" 2>/dev/null | grep -v 'scripts/scan_secrets.sh' | grep -v 'scan-secrets: allow'; then
  echo "secrets scan: credential-like strings found above"; status=1
fi
if [[ -f private/terms.txt ]]; then
  while IFS= read -r term; do
    [[ -z "$term" || "$term" == \#* ]] && continue
    if grep -nIiF -- "$term" "${files[@]}" >/dev/null 2>&1; then
      echo "secrets scan: a private assessment term appears in a publishable file:"
      grep -lIiF -- "$term" "${files[@]}"; status=1
    fi
  done < private/terms.txt
else
  echo "secrets scan: private/terms.txt not present; private-term check skipped (create it locally to enable)"
fi
[[ $status -eq 0 ]] && echo "secrets scan: clean (${#files[@]} files)"
exit $status
