#!/usr/bin/env bash
# Real, destructive integration on ONE fresh loopback-forwarded disposable Ubuntu guest.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd -P)
msg() { python3 "$here/messages.py" "$@"; }
if [[ $# != 6 || -z ${SSH_AUTH_SOCK:-} ]]; then msg guest_usage >&2; exit 2; fi
state=$1 port=$2 admin=$3 host=$4 wrong=$5 profile=$6
cli=("$here/onboard.py" --state "$state")
"${cli[@]}" prepare local-vm --port "$port" --public-key "$admin" --profile "$profile"
name=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["name"])' "$state/installation.json")
printf '[127.0.0.1]:%s %s\n' "$port" "$(cat "$host")" > "$state/audit-hosts"
ssh_audit=(ssh -F /dev/null -p "$port" -i "$admin" -o IdentitiesOnly=yes -o BatchMode=yes -o ForwardAgent=no -o StrictHostKeyChecking=yes -o GlobalKnownHostsFile=/dev/null -o "UserKnownHostsFile=$state/audit-hosts" ubuntu@127.0.0.1)
clean_guest() { "${ssh_audit[@]}" 'sudo -n test ! -e /var/lib/manage-next/k3s-single-server && test ! -e /usr/local/bin/k3s'; }
clean_guest
"${cli[@]}" plan | tee "$state/preview.log"
profile_plan=$( (cd "$state/profile" && ./plan) )
python3 -c 'import pathlib,sys; sys.exit(sys.argv[1] not in pathlib.Path(sys.argv[2]).read_text())' "$profile_plan" "$state/preview.log"
clean_guest
msg guest_preview
if "${cli[@]}" deploy <<< NO; then exit 1; fi
[[ $(cat "$state/phase") == new && ! -f $state/terraform.tfstate ]]
if "${cli[@]}" install --host-key "$host"; then exit 1; fi
clean_guest
msg guest_refused
"${cli[@]}" deploy <<< "$(msg approve_deploy name="$name")"
if "${cli[@]}" install --host-key "$wrong" > "$state/wrong-host.log" 2>&1; then exit 1; fi
grep -Fq 'Host key verification failed' "$state/wrong-host.log"
clean_guest
msg guest_wrong_host
"${cli[@]}" install --host-key "$host"
"${ssh_audit[@]}" 'sudo -n test -f /var/lib/manage-next/k3s-single-server/installed && sudo -n k3s kubectl get nodes -o wide'
# Verify the actual privileged invocation on the guest, not just translated client output.
verify_handoff() {
  "${ssh_audit[@]}" 'sudo -n journalctl _COMM=sudo --no-pager -o cat' |
    grep -F "COMMAND=/usr/bin/env MANAGE_NEXT_LANG=$1 ./install --accept-single-node"
}
language=${MANAGE_NEXT_LANG:-en}
verify_handoff "$language"
other=nl
[[ $language != nl ]] || other=en
MANAGE_NEXT_LANG="$other" "${cli[@]}" install --host-key "$host"
verify_handoff "$other"
"${ssh_audit[@]}" 'sudo -n k3s kubectl wait --for=condition=Ready "node/$(hostname)" --timeout=30s'
msg guest_ready
"${cli[@]}" destroy <<< "$(msg approve_destroy name="$name")"
[[ $(cat "$state/phase") == destroyed ]]
msg guest_cleanup
