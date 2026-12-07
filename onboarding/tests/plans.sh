#!/usr/bin/env bash
# Real, locked provider schemas; mocked provider responses. No cloud API calls.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd -P)
if [[ $# -lt 1 || $# -gt 2 ]]; then python3 "$here/messages.py" matrix_usage >&2; exit 2; fi
public=$(realpath "$1")
profile=$(realpath "${2:-$here/../profiles/k3s-single-server}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
failed=0
for provider in hetzner transip azure aws infomaniak; do
  module=$provider
  case $provider in
    aws) opts=(--account-id 123456789012 --image-id ami-0123456789abcdef0 --subnet-id subnet-0123456789abcdef0); region=eu-west-1; size=t3.medium ;;
    azure) opts=(--subscription-id 00000000-0000-4000-8000-000000000001 --resource-group mn-lab --image-version 24.04.202501010); region=westeurope; size=Standard_B2s ;;
    transip|infomaniak) module=openstack; opts=(--cloud "$provider" --project-id 00000000000040008000000000000001 --image-id 00000000-0000-4000-8000-000000000002); region=dc3-a; size=a2-ram4-disk20-perf1; if [[ $provider == transip ]]; then region=AMS; size='Standard 4GB'; fi ;;
    hetzner) opts=(); region=fsn1; size=cx23 ;;
  esac
  dir=$work/$provider
  "$here/onboard.py" --state "$dir" prepare "$provider" --region "$region" --size "$size" --admin-ip 192.0.2.1 --public-key "$public" --profile "$profile" "${opts[@]}"
  cp "$here/tests/$module.tofutest.hcl" "$dir/"
  python3 "$here/messages.py" --json > "$dir/messages.json"
  tofu -chdir="$dir" init -input=false -lockfile=readonly >/dev/null
  tofu -chdir="$dir" validate
  tofu -chdir="$dir" test -no-color || failed=1
done
exit "$failed"
