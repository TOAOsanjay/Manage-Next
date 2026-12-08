#!/usr/bin/env python3
"""Bounded, redaction-safe rollout diagnostic for the K3s expansion lab.

Turns a Kubernetes state bundle into fixed-schema ROLLOUT_DIAG lines: clamped
integer counts, fixed enum labels and tri-state booleans only. It never echoes
object names, image references, node names, event reasons or messages, Secret or
ConfigMap data, or volume bytes -- those are read for classification and then
dropped. `classify` is a pure function (offline-testable with synthetic input);
`--collect` only runs where kubectl can reach a cluster and merely assembles the
same bundle. A readable-but-unattributable state still yields `unknown`, never a
guess and never raw text.
"""

import argparse
import json
import shlex
import subprocess
import sys

MAXC = 4096
POD_RANK = {
    "unscheduled": 1, "wrong-node": 2, "mount-failed": 3, "image-wait": 4,
    "running-not-ready": 5, "unknown": 6, "ready": 7,
}
MOUNT_REASONS = frozenset({"FailedMount", "FailedAttachVolume"})
IMAGE_REASONS = frozenset({"ImagePullBackOff", "ErrImagePull"})


def _int(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(MAXC, n))


def _bool(value):
    if value is True:
        return "true"
    if value is False:
        return "false"
    return "unknown"


def _containers_ready(pod):
    statuses = (pod.get("status") or {}).get("containerStatuses")
    if not isinstance(statuses, list) or not statuses:
        return False
    return all(isinstance(c, dict) and c.get("ready") is True for c in statuses)


def _pod_state(pod, ready_nodes, mount_signal):
    spec = pod.get("spec") or {}
    status = pod.get("status") or {}
    node = spec.get("nodeName")
    if not isinstance(node, str) or not node:
        return "unscheduled"
    if isinstance(ready_nodes, list) and node not in ready_nodes:
        return "wrong-node"
    phase = status.get("phase")
    if mount_signal and phase != "Running":
        return "mount-failed"
    reasons = set()
    for c in status.get("containerStatuses") or []:
        waiting = (c.get("state") or {}).get("waiting") if isinstance(c, dict) else None
        if isinstance(waiting, dict) and isinstance(waiting.get("reason"), str):
            reasons.add(waiting["reason"])
    if reasons & IMAGE_REASONS:
        return "image-wait"
    if phase == "Running":
        return "ready" if _containers_ready(pod) else "running-not-ready"
    return "unknown"


def _pv_hosts(pv):
    spec = pv.get("spec") if isinstance(pv, dict) else None
    affinity = (spec or {}).get("nodeAffinity") if isinstance(spec, dict) else None
    required = (affinity or {}).get("required") if isinstance(affinity, dict) else None
    terms = (required or {}).get("nodeSelectorTerms") if isinstance(required, dict) else None
    if not isinstance(terms, list):
        return None
    hosts = set()
    for term in terms:
        for expr in (term or {}).get("matchExpressions", []) or []:
            if isinstance(expr, dict) and expr.get("key") == "kubernetes.io/hostname":
                values = expr.get("values")
                if isinstance(values, list):
                    hosts.update(v for v in values if isinstance(v, str))
    return hosts or None


def _unknown():
    return [
        "ROLLOUT_DIAG api=unknown",
        "ROLLOUT_DIAG deployment=unknown generation=unknown desired=0 updated=0 ready=0 available=0",
        "ROLLOUT_DIAG pods total=0 ready=0 state=unknown",
        "ROLLOUT_DIAG storage claim_bound=unknown node_matches_pv=unknown expected_dir_present=unknown",
    ]


def classify(bundle):
    if not isinstance(bundle, dict):
        return _unknown()
    api = bundle.get("api_ok")
    if api is not True:
        label = "unavailable" if api is False else "unknown"
        return ["ROLLOUT_DIAG api=" + label] + _unknown()[1:]

    dep = bundle.get("deployment")
    ready_nodes = bundle.get("ready_nodes")
    ready_nodes = ready_nodes if isinstance(ready_nodes, list) else None

    if isinstance(dep, dict) and isinstance(dep.get("metadata"), dict):
        dep_label = "present"
        generation = dep["metadata"].get("generation")
        observed = (dep.get("status") or {}).get("observedGeneration")
        gen_label = "matched" if isinstance(generation, int) and isinstance(observed, int) and observed >= generation else (
            "stale" if isinstance(generation, int) and isinstance(observed, int) else "unknown")
        spec = dep.get("spec") or {}
        status = dep.get("status") or {}
        desired, updated = _int(spec.get("replicas")), _int(status.get("updatedReplicas"))
        ready, available = _int(status.get("readyReplicas")), _int(status.get("availableReplicas"))
    elif dep is None:
        dep_label, gen_label = "absent", "unknown"
        desired = updated = ready = available = 0
    else:
        dep_label, gen_label = "unknown", "unknown"
        desired = updated = ready = available = 0

    pods = bundle.get("pods") if isinstance(bundle.get("pods"), list) else []
    reasons = bundle.get("event_reasons")
    mount_signal = bool(set(reasons) & MOUNT_REASONS) if isinstance(reasons, list) else False
    total = ready_count = 0
    worst = None
    for pod in pods[:MAXC]:
        if not isinstance(pod, dict):
            continue
        total += 1
        state = _pod_state(pod, ready_nodes, mount_signal)
        if state == "ready":
            ready_count += 1
        if worst is None or POD_RANK.get(state, 6) < POD_RANK.get(worst, 6):
            worst = state
    pod_state = worst if worst else ("none" if total == 0 else "unknown")

    pvc = bundle.get("pvc")
    claim_bound = "unknown"
    if isinstance(pvc, dict):
        claim_bound = "true" if (pvc.get("status") or {}).get("phase") == "Bound" else "false"
    pv = bundle.get("pv")
    node_matches = "unknown"
    if isinstance(pv, dict) and isinstance(ready_nodes, list):
        hosts = _pv_hosts(pv)
        if hosts is not None:
            node_matches = "true" if hosts & set(ready_nodes) else "false"

    return [
        "ROLLOUT_DIAG api=ok",
        f"ROLLOUT_DIAG deployment={dep_label} generation={gen_label} desired={desired} "
        f"updated={updated} ready={ready} available={available}",
        f"ROLLOUT_DIAG pods total={min(total, MAXC)} ready={min(ready_count, MAXC)} state={pod_state}",
        f"ROLLOUT_DIAG storage claim_bound={claim_bound} node_matches_pv={node_matches} "
        f"expected_dir_present={_bool(bundle.get('expected_dir_present'))}",
    ]


def _run(argv):
    proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def _json(argv):
    rc, out, err = _run(argv)
    if rc != 0:
        return None, err
    try:
        return json.loads(out), None
    except (json.JSONDecodeError, ValueError):
        return None, "decode"


def collect(kube, namespace, deployment, expected_dir_present=None):
    bundle = {"api_ok": True}
    dep, err = _json(kube + ["-n", namespace, "get", "deployment", deployment, "-o", "json"])
    if dep is None:
        notfound = "notfound" in (err or "").lower() or "not found" in (err or "").lower()
        if err != "decode" and notfound:
            bundle["deployment"] = None
        else:
            return {"api_ok": False}
    else:
        bundle["deployment"] = dep

    nodes, _ = _json(kube + ["get", "nodes", "-o", "json"])
    ready = []
    for node in (nodes or {}).get("items", []) if isinstance(nodes, dict) else []:
        conds = {c.get("type"): c.get("status")
                 for c in (node.get("status") or {}).get("conditions", []) if isinstance(c, dict)}
        if conds.get("Ready") == "True":
            name = (node.get("metadata") or {}).get("name")
            if isinstance(name, str):
                ready.append(name)
    bundle["ready_nodes"] = ready

    dep_uid = ((bundle.get("deployment") or {}).get("metadata") or {}).get("uid")
    rs_uids = set()
    rslist, _ = _json(kube + ["-n", namespace, "get", "replicasets", "-o", "json"])
    for rs in (rslist or {}).get("items", []) if isinstance(rslist, dict) else []:
        for owner in (rs.get("metadata") or {}).get("ownerReferences", []) or []:
            if isinstance(owner, dict) and owner.get("uid") == dep_uid:
                uid = (rs.get("metadata") or {}).get("uid")
                if isinstance(uid, str):
                    rs_uids.add(uid)

    pods = []
    podlist, _ = _json(kube + ["-n", namespace, "get", "pods", "-o", "json"])
    for pod in (podlist or {}).get("items", []) if isinstance(podlist, dict) else []:
        for owner in (pod.get("metadata") or {}).get("ownerReferences", []) or []:
            if isinstance(owner, dict) and owner.get("uid") in rs_uids:
                pods.append(pod)
                break
    bundle["pods"] = pods

    claim = None
    volumes = ((((bundle.get("deployment") or {}).get("spec") or {}).get("template") or {}).get("spec") or {}).get("volumes") or []
    for volume in volumes if isinstance(volumes, list) else []:
        name = ((volume or {}).get("persistentVolumeClaim") or {}).get("claimName")
        if isinstance(name, str):
            claim = name
            break
    if claim:
        pvc, _ = _json(kube + ["-n", namespace, "get", "pvc", claim, "-o", "json"])
        if isinstance(pvc, dict):
            bundle["pvc"] = pvc
            volume_name = (pvc.get("spec") or {}).get("volumeName")
            if isinstance(volume_name, str) and volume_name:
                pv, _ = _json(kube + ["get", "pv", volume_name, "-o", "json"])
                if isinstance(pv, dict):
                    bundle["pv"] = pv

    pod_names = {(p.get("metadata") or {}).get("name") for p in pods if isinstance(p, dict)}
    reasons = set()
    events, _ = _json(kube + ["-n", namespace, "get", "events", "-o", "json"])
    for event in (events or {}).get("items", []) if isinstance(events, dict) else []:
        involved = event.get("involvedObject") or {}
        if involved.get("kind") == "Pod" and involved.get("name") in pod_names:
            reason = event.get("reason")
            if reason in MOUNT_REASONS or reason in IMAGE_REASONS:
                reasons.add(reason)
    bundle["event_reasons"] = sorted(reasons)
    if expected_dir_present is not None:
        bundle["expected_dir_present"] = expected_dir_present
    return bundle


def main(argv=None):
    parser = argparse.ArgumentParser(description="Bounded rollout diagnostic (no raw text).")
    parser.add_argument("--collect", action="store_true", help="gather the bundle via kubectl")
    parser.add_argument("--kubectl", default="kubectl", help="kubectl command prefix")
    parser.add_argument("--kubeconfig", help="kubeconfig for --collect")
    parser.add_argument("--namespace", default="default")
    parser.add_argument("--deployment", default="echo")
    parser.add_argument("--expected-dir-present", choices=["true", "false"],
                        help="caller-supplied local-path check; never derived here")
    args = parser.parse_args(argv)

    if args.collect:
        kube = shlex.split(args.kubectl)
        if args.kubeconfig:
            kube += ["--kubeconfig", args.kubeconfig]
        edp = {"true": True, "false": False}.get(args.expected_dir_present)
        bundle = collect(kube, args.namespace, args.deployment, edp)
        code = 0
    else:
        try:
            bundle = json.load(sys.stdin)
            code = 0
        except (json.JSONDecodeError, ValueError):
            bundle, code = {}, 2
    for line in classify(bundle):
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
