#!/usr/bin/env bash
# Set up the hub's server (M5 S5, ADR-0010). Run on the server as root; every stage can be
# run again.
#
#   server-setup.sh base       updates, Docker, Tailscale, SSH and firewall settings
#   server-setup.sh volume     encrypt the empty second disk (asks for a new passphrase)
#   server-setup.sh close-ssh  refuse SSH from the internet; Tailscale only from then on
#   server-setup.sh firewall   write and apply only the containers' firewall rules
#   server-setup.sh hub        build and start the hub, on the tailnet only
#
# After each reboot the data stays locked, and Docker off, until `sudo hub-unlock`.
set -euo pipefail

DATA=/srv/hubnisio
MAPPED=hubnisio-data
LABEL=hubnisio-luks
REPO=https://github.com/miguelmdionisio/Hubnisio.git

[ "$(id -u)" -eq 0 ] || { echo "Run it with sudo." >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a

# Save a repository's key, only if it is the one we expect.
repo_key() { # url, fingerprint, file
    local tmp
    tmp=$(mktemp)
    curl -fsSL --retry 3 "$1" -o "$tmp"
    if ! grep -q "^fpr:.*:$2:" <<<"$(gpg --show-keys --with-colons "$tmp" 2>/dev/null)"; then
        rm -f "$tmp"
        echo "The key at $1 isn't the expected one." >&2
        exit 1
    fi
    gpg --yes --dearmor -o "$3" "$tmp" 2>/dev/null || cp "$tmp" "$3"
    chmod 644 "$3"
    rm -f "$tmp"
}

# What a taken-over container must not reach: Oracle's metadata service (but its DNS), the
# tailnet and Oracle's private network. In the mangle table, which comes before the filter
# table: there, Tailscale puts a rule that accepts everything bound for the tailnet ahead of
# Docker's own DOCKER-USER chain.
firewall() {
    cat >/usr/local/sbin/hub-container-firewall <<'EOF'
#!/bin/sh
set -e
iptables -t mangle -N HUB-CONTAINERS 2>/dev/null || iptables -t mangle -F HUB-CONTAINERS
iptables -t mangle -A HUB-CONTAINERS -d 169.254.169.254 -p udp --dport 53 -j RETURN
iptables -t mangle -A HUB-CONTAINERS -d 169.254.169.254 -p tcp --dport 53 -j RETURN
for net in 169.254.0.0/16 100.64.0.0/10 10.0.0.0/8; do
    iptables -t mangle -A HUB-CONTAINERS -d "$net" -m conntrack --ctstate NEW -j DROP
done
iptables -t mangle -C FORWARD -j HUB-CONTAINERS 2>/dev/null ||
    iptables -t mangle -I FORWARD -j HUB-CONTAINERS
EOF
    chmod 755 /usr/local/sbin/hub-container-firewall
}

base() {
    # Written before Docker is installed, so it never starts, or writes anything, outside the
    # encrypted disk.
    mkdir -p "$DATA" /etc/docker /etc/containerd
    for unit in docker containerd; do
        mkdir -p "/etc/systemd/system/$unit.service.d"
        cat >"/etc/systemd/system/$unit.service.d/hubnisio.conf" <<EOF
[Unit]
ConditionPathIsMountPoint=$DATA
EOF
    done
    cat >>/etc/systemd/system/docker.service.d/hubnisio.conf <<'EOF'

[Service]
ExecStartPost=/usr/local/sbin/hub-container-firewall
EOF
    cat >/etc/docker/daemon.json <<EOF
{
  "data-root": "$DATA/docker",
  "live-restore": true,
  "no-new-privileges": true,
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
EOF
    # Docker keeps its images in containerd, so that moves too.
    cat >/etc/containerd/config.toml <<EOF
version = 3
root = "$DATA/containerd"
disabled_plugins = ["io.containerd.grpc.v1.cri"]
EOF

    firewall

    cat >/usr/local/sbin/hub-unlock <<EOF
#!/bin/sh
# Unlock the hub's disk and start Docker, which brings its containers back.
set -e
[ "\$(id -u)" -eq 0 ] || { echo "Run it with sudo." >&2; exit 1; }
[ -e /dev/mapper/$MAPPED ] || cryptsetup open /dev/disk/by-label/$LABEL $MAPPED
mountpoint -q $DATA || mount -o noatime /dev/mapper/$MAPPED $DATA
systemctl start containerd docker
echo "Unlocked."
EOF
    chmod 755 /usr/local/sbin/hub-unlock

    # No crash dumps: they would put memory, with its secrets, on the unencrypted disk.
    echo 'kernel.core_pattern=|/bin/false' >/etc/sysctl.d/90-hubnisio.conf
    systemctl disable --now apport.service 2>/dev/null || true
    sysctl -q --system

    cat >/etc/ssh/sshd_config.d/01-hubnisio.conf <<'EOF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
X11Forwarding no
AllowAgentForwarding no
AllowUsers ubuntu
EOF
    sshd -t
    systemctl reload ssh

    # Security updates by themselves, Docker's and Tailscale's too; reboots by hand, because
    # the disk has to be unlocked after one.
    cat >/etc/apt/apt.conf.d/52hubnisio <<'EOF'
Unattended-Upgrade::Origins-Pattern { "origin=Docker"; "origin=Tailscale"; };
Unattended-Upgrade::Automatic-Reboot "false";
Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
Dpkg::Options { "--force-confdef"; "--force-confold"; };
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

    # Oracle's image filters IPv4 only. From the next boot on, IPv6 lets nothing new in either.
    cat >/etc/iptables/rules.v6 <<'EOF'
*filter
:INPUT ACCEPT [0:0]
:FORWARD ACCEPT [0:0]
:OUTPUT ACCEPT [0:0]
-A INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
-A INPUT -p ipv6-icmp -j ACCEPT
-A INPUT -i lo -j ACCEPT
-A INPUT -j REJECT
-A FORWARD -j REJECT
COMMIT
EOF

    # shellcheck source=/dev/null
    . /etc/os-release
    arch=$(dpkg --print-architecture)
    install -m 755 -d /etc/apt/keyrings
    repo_key https://download.docker.com/linux/ubuntu/gpg \
        9DC858229FC7DD38854AE2D88D81803C0EBFCD88 /etc/apt/keyrings/docker.gpg
    repo_key "https://pkgs.tailscale.com/stable/ubuntu/$VERSION_CODENAME.noarmor.gpg" \
        2596A99EAAB33821893C0A79458CA832957F5868 /etc/apt/keyrings/tailscale.gpg
    echo "deb [arch=$arch signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
        >/etc/apt/sources.list.d/docker.list
    echo "deb [arch=$arch signed-by=/etc/apt/keyrings/tailscale.gpg] https://pkgs.tailscale.com/stable/ubuntu $VERSION_CODENAME main" \
        >/etc/apt/sources.list.d/tailscale.list

    systemctl daemon-reload
    apt-get -o DPkg::Lock::Timeout=300 -qq update
    # rpcbind listens on every address, and nothing here uses it.
    apt-get -qq -y purge rpcbind
    apt-get -qq -y full-upgrade
    apt-get -qq -y install cryptsetup unattended-upgrades docker-ce docker-ce-cli containerd.io \
        docker-buildx-plugin docker-compose-plugin tailscale
    apt-get -qq -y autoremove
    systemctl enable -q docker containerd tailscaled

    echo "Base done."
    [ ! -e /var/run/reboot-required ] || echo "Reboot needed."
}

volume() {
    if [ -e "/dev/disk/by-label/$LABEL" ]; then
        echo "The encrypted disk already exists; unlocking it."
        exec /usr/local/sbin/hub-unlock
    fi
    # Only a whole disk with nothing on it: no partitions, no filesystem, not in use.
    local empty=() disk
    while read -r disk; do
        [ "$(lsblk -nro NAME "$disk" | wc -l)" -eq 1 ] || continue
        [ -z "$(lsblk -dnro MOUNTPOINT "$disk")" ] || continue
        [ -z "$(wipefs --no-act "$disk")" ] || continue
        empty+=("$disk")
    done < <(lsblk -dnpro NAME,TYPE | awk '$2 == "disk" { print $1 }')
    [ ${#empty[@]} -eq 1 ] || { echo "Expected one empty disk, found ${#empty[@]}." >&2; exit 1; }

    disk=${empty[0]}
    echo "Encrypting $disk ($(lsblk -dnro SIZE "$disk")), which is empty."
    echo "Choose a long passphrase and save it in your password manager first: without it the"
    echo "data is gone, and it is asked for after every reboot."
    cryptsetup luksFormat --type luks2 --label "$LABEL" --verify-passphrase --batch-mode "$disk"
    udevadm settle
    echo "Now the same passphrase again, to open it."
    cryptsetup open "$disk" "$MAPPED"
    mkfs.ext4 -q -L hubnisio-data "/dev/mapper/$MAPPED"
    exec /usr/local/sbin/hub-unlock
}

close_ssh() {
    tailscale ip -4 >/dev/null || { echo "Tailscale isn't connected." >&2; exit 1; }
    # Oracle's own rules allow port 22 from anywhere. Tailscale's rules come before them, so
    # SSH over Tailscale keeps working. Edited in the file, never saved from the running
    # rules, which also hold Docker's.
    for file in /etc/iptables/rules.v4 /etc/iptables/rules.v6; do
        sed -i '/^-A INPUT .*--dport 22 .*-j ACCEPT$/d' "$file"
    done
    for tables in iptables ip6tables; do
        $tables -S INPUT | grep -E -- '--dport 22 .*-j ACCEPT$' | sed 's/^-A/-D/' |
            while read -r rule; do
                # shellcheck disable=SC2086
                $tables $rule
            done || true
    done
    echo "SSH from the internet is refused."
}

hub() {
    mountpoint -q "$DATA" || { echo "The disk is locked: run hub-unlock first." >&2; exit 1; }
    local app=$DATA/app secrets=$DATA/secrets name
    name=$(tailscale status --json | jq -r '.Self.DNSName | rtrimstr(".")')
    [ -n "$name" ] || { echo "Tailscale isn't connected." >&2; exit 1; }

    if [ -d "$app/.git" ]; then
        git -C "$app" pull -q --ff-only
    else
        git clone -q "$REPO" "$app"
    fi

    # Made here once and never printed. The containers run as user 10001.
    umask 077
    if [ ! -e "$app/.env.prod" ]; then
        cat >"$app/.env.prod.new" <<EOF
POSTGRES_USER=hubnisio
POSTGRES_PASSWORD=$(openssl rand -hex 32)
POSTGRES_DB=hubnisio
HUBNISIO_APP_DB_PASSWORD=$(openssl rand -hex 32)
HUBNISIO_BACKUP_DB_PASSWORD=$(openssl rand -hex 32)
HUBNISIO_BACKUP_REPOSITORY=
HUBNISIO_PUBLIC_ORIGIN=https://$name
HUBNISIO_SECRETS_DIR=$secrets
HUBNISIO_AI_ENABLED=false
EOF
        mv "$app/.env.prod.new" "$app/.env.prod"
    fi
    mkdir -p "$secrets"/{ai,push,backup}
    if [ ! -e "$secrets/encryption-keys" ]; then
        # The format of backend/scripts/generate_encryption_key.py.
        echo "v1:$(openssl rand -base64 32)" >"$secrets/encryption-keys"
    fi
    chown -R 10001:10001 "$secrets"

    # Two at a time: Caddy and restic are compiled here, and all at once could run out of memory.
    cat >/usr/local/sbin/hub-cli <<EOF
#!/bin/sh
# The hub's admin commands, as in the README: sudo hub-cli --help
cd $app && exec docker compose --env-file .env.prod -f compose.prod.yaml exec api python -m hubnisio.cli "\$@"
EOF
    chmod 755 /usr/local/sbin/hub-cli
    cd "$app"
    local compose=(docker compose --env-file .env.prod -f compose.prod.yaml) web
    "${compose[@]}" build -q web &
    web=$!
    "${compose[@]}" build -q migrate db
    "${compose[@]}" build -q backup
    wait "$web"
    "${compose[@]}" up -d --no-build --wait --wait-timeout 180 api worker web backup
    # The tailnet only. Never `funnel` here, and never to this port (README, "A public address").
    tailscale serve --bg http://127.0.0.1:8080 >/dev/null
    echo "The hub is at https://$name"
}

case ${1:-} in
    base) base ;;
    volume) volume ;;
    close-ssh) close_ssh ;;
    firewall) firewall && /usr/local/sbin/hub-container-firewall ;;
    hub) hub ;;
    *) sed -n '2,11p' "$0" >&2; exit 2 ;;
esac
