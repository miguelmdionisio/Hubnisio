#!/usr/bin/env bash
# Keep asking Oracle for the hub's server until there is capacity (M5 S5). Run in Oracle Cloud
# Shell, after making the `hubnisio` network and subnet. It creates the server only: it changes
# nothing in the network or its firewall.
#
#   bash oracle-retry.sh <ssh-public-key-file>
set -euo pipefail

NAME=hubnisio
SHAPE=VM.Standard.A1.Flex
UBUNTU=26.04
MEMORY_GB=4
EVERY=240 # seconds between rounds; if Oracle answers TooManyRequests often, raise it

[ $# -eq 1 ] || { echo "usage: bash oracle-retry.sh <ssh-public-key-file>" >&2; exit 2; }
KEY=$1
grep -q '^ssh-' "$KEY" 2>/dev/null || { echo "$KEY is not a public key (use the .pub file)." >&2; exit 1; }
C=${OCI_TENANCY:?run this in Oracle Cloud Shell}

# The id of our server if there is one that isn't deleted, or nothing.
server() {
    oci compute instance list --compartment-id "$C" --display-name "$NAME" --all | jq -r '
        [.data[]? | select(."lifecycle-state" | IN("TERMINATED", "TERMINATING") | not)][0].id // empty'
}

finished() {
    ip=$(oci compute instance list-vnics --instance-id "$1" | jq -r '.data[0]."public-ip" // empty') || ip=""
    echo
    echo "The server exists. Public IP: ${ip:-not ready yet, see the console}"
    exit 0
}

vcn=$(oci network vcn list --compartment-id "$C" --display-name "$NAME" | jq -r '.data[0].id // empty')
[ -n "$vcn" ] || { echo "No network called $NAME." >&2; exit 1; }
subnet=$(oci network subnet list --compartment-id "$C" --vcn-id "$vcn" --display-name "$NAME" |
    jq -r '.data[0].id // empty')
[ -n "$subnet" ] || { echo "No subnet called $NAME in that network." >&2; exit 1; }
image=$(oci compute image list --compartment-id "$C" --operating-system "Canonical Ubuntu" \
    --operating-system-version "$UBUNTU" --shape "$SHAPE" --sort-by TIMECREATED --sort-order DESC |
    jq -r '.data[0].id // empty')
[ -n "$image" ] || { echo "No Ubuntu $UBUNTU image for $SHAPE." >&2; exit 1; }
mapfile -t domains < <(oci iam availability-domain list --compartment-id "$C" | jq -r '.data[].name')
[ ${#domains[@]} -gt 0 ] || { echo "No availability domains found." >&2; exit 1; }

id=$(server)
[ -z "$id" ] || finished "$id"

round=0
while true; do
    # One size per round, taking turns: Oracle refuses more than about three requests in a row.
    # 2 processors first; 1 is easier to fit and can be raised later.
    ocpus=$((2 - round % 2))
    for ad in "${domains[@]}"; do
        # An earlier request may have been accepted although it looked failed: look first,
        # and if Oracle can't say, don't ask for a server.
        if ! id=$(server); then
            echo "Couldn't check for an existing server, skipping this try."
            sleep 20
            continue
        fi
        [ -z "$id" ] || finished "$id"
        echo "$(date '+%H:%M') ${ad##*:}, $ocpus OCPU…"
        if out=$(oci compute instance launch --no-retry --compartment-id "$C" \
            --availability-domain "$ad" --display-name "$NAME" --shape "$SHAPE" \
            --shape-config "{\"ocpus\":$ocpus,\"memoryInGBs\":$MEMORY_GB}" \
            --image-id "$image" --subnet-id "$subnet" --assign-public-ip true \
            --ssh-authorized-keys-file "$KEY" --is-pv-encryption-in-transit-enabled true \
            --instance-options '{"areLegacyImdsEndpointsDisabled":true}' 2>&1); then
            sleep 60
            finished "$(server)"
        fi
        # A request can fail on our side after Oracle accepted it: never make a second one.
        id=$(server) || id=""
        [ -z "$id" ] || finished "$id"
        if ! grep -qiE "capacity|TooManyRequests|InternalError|timed out|connection" <<<"$out"; then
            echo "$out" >&2
            exit 1
        fi
        case $out in
            *TooManyRequests*) echo "  Refused: asking too often (TooManyRequests)." ;;
            *[Cc]apacity*) echo "  Refused: no free machine (capacity)." ;;
            *) echo "  Failed: Oracle error or connection problem." ;;
        esac
        sleep 20
    done
    round=$((round + 1))
    echo "No capacity. Trying again in $((EVERY / 60)) minutes."
    sleep "$EVERY"
done
