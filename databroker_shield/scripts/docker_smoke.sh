#!/usr/bin/env bash
# Docker smoke run of the app image against TLS fakes, on the dev machine.
#
# Builds local/databroker-shield, then runs the app container on an internal
# Docker network next to a sidecar (scripts/smoke_fakes.py) that answers as
# imap.test, api.github.com and raw.githubusercontent.com. The network holds
# 172.30.32.2, the Supervisor's Ingress address: a client sidecar pinned there
# (scripts/smoke_ingress.py) drives the panel as the proxy would, and every
# unpinned container draws from .128-.255, so none takes it. A throwaway CA made
# in a scratch directory outside the repository reaches the app only through
# SSL_CERT_FILE; TLS checks stay on. Every container, the network and the
# scratch directory are removed on exit, also after a failed check or Ctrl-C.
#
# The sidecar also plays Home Assistant Core behind the Supervisor's proxy: it
# answers as http://supervisor/core/api, checks the sentinel token and records
# every request. The last section runs the app with that token and checks the
# sensors, drafts, notification, recovery and secret hygiene against it
# (scripts/smoke_core.py), and then a Core that answers 405 to every delete; the
# sections before it run without a token, as Slices 3 and 4 did. A final run on fresh data and a fresh fake starts inside a 502
# window and proves the cycle's notification is sent once Core answers again.
#
# The sidecar also answers Core's WebSocket at /core/websocket with a dashboard
# resource list. The card section starts the app five times on one fresh fake,
# beside three seeded foreign resources: it installs the card, a restart leaves
# it alone, the option off removes it, YAML resources get a notification instead,
# and safe mode waits for the next try. Every start gets the hostname the
# Supervisor gives a local app.
#
# The sidecar also answers as smtp.test, a TLS mail server on 465 that takes the
# sentinel login only and records every session (KTD14). The send section
# drives scripts/smoke_send.py: a code confirms a person's address, two letters
# go out at a daily limit of 3 and a third does not, a 550 5.4.5 pauses sending
# also across a restart, and the password, the token and the code show only
# where they belong. Its letters go to broker addresses from the fixture, which
# only this fake on the internal network ever sees.
#
# The replies section, after it, drives scripts/smoke_replies.py on the same fake
# and data: the control port puts a "we have deleted" reply to the first letter
# and a 5.2.2 report on the second into the fake IMAP server's main folder, a
# restart runs a cycle, and the panel and the sensors show the first letter
# deleted and the second bounced with its resend as the next step (AE1, AE5).
# The resend itself waits a day on the real clock, so the unit tests prove it.
# No word of either mail may reach /data or the app log.
#
# Usage: scripts/docker_smoke.sh   (exits 0 when every check passed)

set -euo pipefail

DOCKER=${DOCKER:-docker}
APP_DIR=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=local/databroker-shield
PLATFORM=linux/amd64
RUN=dbs-smoke-$$
NETWORK=$RUN-net
FAKES=$RUN-fakes
APP=$RUN-app
CLIENT=$RUN-client
SUBNET=172.30.32.0/24
UNPINNED=172.30.32.128/25
INGRESS_IP=172.30.32.2
APP_IP=172.30.32.10
# The hostname the Supervisor gives a local app (KTD14); no mail may name it.
APP_HOST=local-databroker-shield
# Invented Home Assistant user IDs: 32 lowercase hex characters, as HA makes them.
USER_A=3f9c2a7e5b1d4c8a9e6f0b2d4a7c1e5f
USER_B=b8e1d4f7a2c5e9b3d6f0a4c7e1b5d8f2
CLI_NAME="Otto Normalverbraucher"
# Invented values only: the sentinel must never show up in logs or /data.
SENTINEL=Smoke-Sentinel-Pw-4b8e
USER_NAME=scan.worker@mail.example.org
ADDRESS=shield@mail.example.org
TOKEN=Smoke-Sentinel-Token-7c1d
CONTROL=supervisor:8081
NOTIFY_ENTITY=notify.smoke_phone
SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/dbs-smoke.XXXXXX")

cleanup() {
    "$DOCKER" rm -f "$APP" "$FAKES" "$CLIENT" >/dev/null 2>&1 || true
    "$DOCKER" network rm "$NETWORK" >/dev/null 2>&1 || true
    rm -rf "$SCRATCH"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

step() { printf '\n== %s\n' "$*"; }
pass() { printf 'ok   %s\n' "$*"; }
fail() {
    printf 'FAIL %s\n' "$*" >&2
    exit 1
}

# Wait until the container's log holds the n-th line matching a pattern.
wait_for_log() {
    local container=$1 pattern=$2 count=${3:-1} seconds=${4:-240}
    local waited=0
    while ((waited < seconds)); do
        if (($("$DOCKER" logs "$container" 2>&1 | grep -c -- "$pattern" || true) >= count)); then
            return 0
        fi
        if [[ $("$DOCKER" inspect -f '{{.State.Running}}' "$container") != true ]]; then
            "$DOCKER" logs "$container" >&2 || true
            fail "$container stopped while waiting for: $pattern"
        fi
        sleep 1
        waited=$((waited + 1))
    done
    "$DOCKER" logs "$container" >&2 || true
    fail "timed out waiting in $container for: $pattern"
}

# The n-th status block (1-based) of a container's log.
block() {
    "$DOCKER" logs "$1" 2>/dev/null | awk -v n="$2" '
        /^Cycle started / { seen++ }
        seen == n { print }
        seen == n && /^Next cycle: / { exit }'
}

expect_line() {
    grep -qxF -- "$2" <<<"$1" || {
        printf '%s\n' "$1" >&2
        fail "missing line: $2"
    }
    pass "$2"
}

expect_prefix() {
    grep -q -- "^$2" <<<"$1" || {
        printf '%s\n' "$1" >&2
        fail "missing line starting with: $2"
    }
    pass "$2..."
}

# Write options.json into a fresh data directory; extra JSON members may follow.
make_data() {
    local data=$SCRATCH/$1 mailbox=$2
    mkdir -p "$data"
    local members='"interval_hours": 24, "upstream_repo": "gary23w/f-ck_data_brokers",
        "upstream_ref": "main", "mailbox_port": 993'
    if [[ $mailbox == mailbox ]]; then
        members+=", \"mailbox_host\": \"imap.test\", \"mailbox_user\": \"$USER_NAME\",
            \"mailbox_password\": \"$SENTINEL\", \"mailbox_address\": \"$ADDRESS\""
    fi
    printf '{%s%s}\n' "$members" "${3:-}" >"$data/options.json"
}

start_fakes() {
    "$DOCKER" rm -f "$FAKES" >/dev/null 2>&1 || true
    "$DOCKER" run -d --name "$FAKES" --platform "$PLATFORM" --log-opt max-size=1m \
        --network "$NETWORK" \
        --network-alias imap.test \
        --network-alias smtp.test \
        --network-alias api.github.com \
        --network-alias raw.githubusercontent.com \
        --network-alias supervisor \
        -v "$APP_DIR/tests:/smoke/tests:ro" \
        -v "$APP_DIR/scripts:/smoke/scripts:ro" \
        -v "$SCRATCH/server:/smoke/certs:ro" \
        -e PYTHONPATH=/smoke:/opt/databroker_shield \
        -e SMOKE_TOKEN="$TOKEN" \
        -e SMOKE_USER="$USER_NAME" \
        -e SMOKE_SENTINEL="$SENTINEL" \
        --entrypoint /usr/local/bin/python3 \
        "$IMAGE" /smoke/scripts/smoke_fakes.py --certs /smoke/certs --github "$1" >/dev/null
    wait_for_log "$FAKES" "fakes ready" 1 120
}

# Start the app on a data directory; a second argument "core" gives it the token.
# The hostname is the one the Supervisor gives a local app (KTD14).
start_app() {
    local token=()
    [[ ${2:-} == core ]] && token=(-e SUPERVISOR_TOKEN="$TOKEN")
    "$DOCKER" rm -f "$APP" >/dev/null 2>&1 || true
    "$DOCKER" run -d --name "$APP" --platform "$PLATFORM" --log-opt max-size=1m \
        --network "$NETWORK" --ip "$APP_IP" --hostname "$APP_HOST" \
        -v "$SCRATCH/$1:/data" \
        -v "$SCRATCH/trust:/trust:ro" \
        -e SSL_CERT_FILE=/trust/ca.pem \
        -e SSL_CERT_DIR=/trust/empty \
        ${token[@]+"${token[@]}"} \
        "$IMAGE" >/dev/null
}

# Run scripts/smoke_ingress.py against the app's panel. The first argument is
# "ingress" for a client at the Supervisor's address or "foreign" for any other;
# options for docker run (such as -d) and then the client's arguments follow.
panel_client() {
    local pin=()
    [[ $1 == ingress ]] && pin=(--ip "$INGRESS_IP")
    shift
    local options=()
    while [[ $1 == -* ]]; do
        options+=("$1")
        shift
    done
    "$DOCKER" run --rm --name "$CLIENT" --platform "$PLATFORM" --log-opt max-size=1m \
        --network "$NETWORK" ${pin[@]+"${pin[@]}"} ${options[@]+"${options[@]}"} \
        -v "$APP_DIR/scripts:/smoke/scripts:ro" \
        -e SMOKE_SENTINEL="$SENTINEL" \
        -e SMOKE_TOKEN="$TOKEN" \
        --entrypoint /usr/local/bin/python3 \
        "$IMAGE" /smoke/scripts/smoke_ingress.py --host "$APP_IP" "$@"
}

# Run scripts/smoke_core.py against the fake Core's control port.
core_check() {
    "$DOCKER" run --rm --name "$CLIENT" --platform "$PLATFORM" --log-opt max-size=1m \
        --network "$NETWORK" \
        -v "$APP_DIR/scripts:/smoke/scripts:ro" \
        -e SMOKE_SENTINEL="$SENTINEL" \
        -e SMOKE_TOKEN="$TOKEN" \
        --entrypoint /usr/local/bin/python3 \
        "$IMAGE" /smoke/scripts/smoke_core.py --control "$CONTROL" "$@"
}

# Run scripts/smoke_send.py at the Supervisor's address against the panel, the fake
# mail server and the fake Core, with the send data and the saved app log read-only.
send_check() {
    "$DOCKER" run --rm --name "$CLIENT" --platform "$PLATFORM" --log-opt max-size=1m \
        --network "$NETWORK" --ip "$INGRESS_IP" \
        -v "$APP_DIR/scripts:/smoke/scripts:ro" \
        -v "$APP_DIR/tests/fixtures/upstream/new:/smoke/fixture:ro" \
        -v "$SCRATCH/send:/data:ro" \
        -v "$SCRATCH/send-log:/smoke/log:ro" \
        -e SMOKE_SENTINEL="$SENTINEL" \
        -e SMOKE_TOKEN="$TOKEN" \
        --entrypoint /usr/local/bin/python3 \
        "$IMAGE" /smoke/scripts/smoke_send.py --host "$APP_IP" --control "$CONTROL" \
        --work-address "$ADDRESS" "$@"
}

# Run scripts/smoke_replies.py like smoke_send.py: at the Supervisor's address,
# with the send data and the saved app log read-only.
replies_check() {
    "$DOCKER" run --rm --name "$CLIENT" --platform "$PLATFORM" --log-opt max-size=1m \
        --network "$NETWORK" --ip "$INGRESS_IP" \
        -v "$APP_DIR/scripts:/smoke/scripts:ro" \
        -v "$SCRATCH/send:/data:ro" \
        -v "$SCRATCH/send-log:/smoke/log:ro" \
        -e SMOKE_SENTINEL="$SENTINEL" \
        -e SMOKE_TOKEN="$TOKEN" \
        --entrypoint /usr/local/bin/python3 \
        "$IMAGE" /smoke/scripts/smoke_replies.py --host "$APP_IP" --control "$CONTROL" "$@"
}

# Run the CLI on a data directory while no app container uses it.
cli_on() {
    local data=$1
    shift
    "$DOCKER" run --rm --name "$CLIENT" --platform "$PLATFORM" --log-opt max-size=1m \
        -v "$SCRATCH/$data:/data" \
        --entrypoint /usr/local/bin/python3 \
        "$IMAGE" -m databroker_shield --db /data/databroker-shield.sqlite3 "$@"
}

# Run the app in the foreground until it exits; prints its output.
run_app_to_exit() {
    "$DOCKER" run --rm --platform "$PLATFORM" --log-opt max-size=1m \
        --network "$NETWORK" \
        -v "$SCRATCH/$1:/data" \
        -v "$SCRATCH/trust:/trust:ro" \
        -e SSL_CERT_FILE=/trust/ca.pem \
        -e SSL_CERT_DIR=/trust/empty \
        "$IMAGE" 2>&1
}

expect_stop() {
    local data=$1 message=$2 output code=0
    output=$(run_app_to_exit "$data") || code=$?
    ((code != 0)) || fail "$data: container exited 0"
    [[ $(grep -c '^error: ' <<<"$output") == 1 ]] || fail "$data: not exactly one error line"
    expect_line "$output" "error: $message"
    no_sentinel "$output" "$data output"
    pass "$data: exit code $code"
}

# Start the app with the token on the card data and wait for a card line.
card_start() {
    start_app card core
    wait_for_log "$APP" "^$1\$" 1 120
}

# The app wrote exactly these card lines and no secret or module URL; then stop it
# and check that /data holds no token (AE9).
card_stop() {
    local log
    log=$("$DOCKER" logs "$APP" 2>&1)
    [[ $(grep '^card: ' <<<"$log") == "$1" ]] || {
        printf '%s\n' "$log" >&2
        fail "card lines are not: $1"
    }
    pass "card lines: ${1//$'\n'/ | }"
    if grep -qF 'data:text/' <<<"$log"; then fail "a module URL in the app log"; fi
    no_sentinel "$log" "app log"
    "$DOCKER" stop -t 10 "$APP" >/dev/null
    "$DOCKER" rm -f "$APP" >/dev/null
    for file in "$SCRATCH/card"/*; do
        if grep -qaF -- "$TOKEN" "$file"; then fail "token in $(basename "$file")"; fi
    done
    pass "no token in /data"
}

no_sentinel() {
    if grep -qF -- "$SENTINEL" <<<"$1"; then fail "sentinel in $2"; fi
    if grep -qF -- "$TOKEN" <<<"$1"; then fail "token in $2"; fi
    if grep -qF -- "$USER_NAME" <<<"$1"; then fail "mailbox user in $2"; fi
    if grep -qF -- "$ADDRESS" <<<"$1"; then fail "mailbox address in $2"; fi
    pass "no secret in $2"
}

step "Build the image"
"$DOCKER" build --quiet --platform "$PLATFORM" -t "$IMAGE" "$APP_DIR" >/dev/null
version=$("$DOCKER" run --rm --platform "$PLATFORM" --entrypoint /usr/local/bin/python3 "$IMAGE" --version)
[[ $version == "Python 3.14."* ]] || fail "unexpected interpreter: $version"
pass "$version"
leftovers=$("$DOCKER" run --rm --platform "$PLATFORM" --entrypoint /bin/sh "$IMAGE" -c \
    'find / -xdev \( -name tests -o -name .venv -o -name mutants -o -name __pycache__ \) \
        -not -path "/usr/local/lib/python3.14/*" -print 2>/dev/null; ls -A /opt/databroker_shield')
[[ $leftovers == databroker_shield ]] || fail "image holds more than the package: $leftovers"
pass "image holds no tests, .venv, mutants or caches"

step "Make the throwaway CA, server certificate and options"
mkdir -p "$SCRATCH/ca" "$SCRATCH/server" "$SCRATCH/trust/empty"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 \
    -subj "/CN=databroker-shield smoke CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign" \
    -keyout "$SCRATCH/ca/ca.key" -out "$SCRATCH/trust/ca.pem" 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
    -subj "/CN=imap.test" \
    -keyout "$SCRATCH/server/server.key" -out "$SCRATCH/ca/server.csr" 2>/dev/null
# Python's strict X.509 checks want the key identifiers and usages spelled out.
cat >"$SCRATCH/ca/server.ext" <<'EXT'
subjectAltName=DNS:imap.test,DNS:smtp.test,DNS:api.github.com,DNS:raw.githubusercontent.com
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid
EXT
openssl x509 -req -in "$SCRATCH/ca/server.csr" -CA "$SCRATCH/trust/ca.pem" \
    -CAkey "$SCRATCH/ca/ca.key" -CAcreateserial -days 1 -extfile "$SCRATCH/ca/server.ext" \
    -out "$SCRATCH/server/server.pem" 2>/dev/null
chmod 644 "$SCRATCH/server/server.key"
make_data ae1 mailbox
make_data ae2-mailbox mailbox
make_data ae2-none none
make_data ae3-interval none ', "interval_hours": 0'
make_data ae3-password mailbox ', "mailbox_password": "qzxv wkpj"'
make_data ae3-schema none
# Port 1993 of the fake mail server refuses every login.
make_data panel mailbox ', "mailbox_port": 1993'
make_data ha mailbox ", \"notify_entity\": \"$NOTIFY_ENTITY\""
make_data ae5 mailbox ", \"notify_entity\": \"$NOTIFY_ENTITY\""
make_data card none
SEND_OPTIONS=', "smtp_host": "smtp.test", "smtp_port": 465'
make_data send mailbox "$SEND_OPTIONS, \"daily_send_limit\": 3"
mkdir -p "$SCRATCH/send-log"
pass "certificates and options in $SCRATCH"

"$DOCKER" network create --internal --subnet "$SUBNET" --ip-range "$UNPINNED" "$NETWORK" >/dev/null
start_fakes on

step "AE1: first cycle syncs, scans and keeps the secret"
start_app ae1
wait_for_log "$APP" "^Next cycle: "
first=$(block "$APP" 1)
printf '%s\n' "$first"
expect_line "$first" "Sync: applied from github:gary23w/f-ck_data_brokers@main (commit e75fc42)"
expect_line "$first" "broker: 1773 added"
expect_line "$first" "Scan: done"
expect_line "$first" "main: 1 read, 1 matched, 0 skipped"
expect_line "$first" "junk: 1 read, 1 matched, 0 skipped"
expect_prefix "$first" 'new  ca-1461  "33 Mile Radius LLC"  strong  mail.33mileradius.com  main'
expect_prefix "$first" 'new  ca-1461  "33 Mile Radius LLC"  weak  mail.33mileradius.com  junk'
no_sentinel "$("$DOCKER" logs "$APP" 2>&1)" "app log"
for file in "$SCRATCH/ae1"/*; do
    [[ $(basename "$file") == options.json ]] && continue
    if grep -qaF -- "$SENTINEL" "$file"; then fail "sentinel in $(basename "$file")"; fi
done
pass "no sentinel in /data besides options.json"
files=$(cd "$SCRATCH/ae1" && ls -A | tr '\n' ' ')
[[ $files == "databroker-shield.sqlite3 options.json " ]] || fail "/data during sleep: $files"
pass "/data during sleep: $files"
# Ignored besides /run and /tmp: the bind-mount points, and the translation cache
# that Rosetta writes when the amd64 image runs emulated on Apple silicon.
changed=$("$DOCKER" diff "$APP" | awk '{ print $2 }' |
    grep -vE '^/(run|tmp)(/|$)' |
    grep -vxE '/data|/trust|/root|/root/\.cache|/root/\.cache/rosetta(/.*)?' || true)
[[ -z $changed ]] || fail "container changed outside /run and /tmp: $changed"
[[ -z $("$DOCKER" exec "$APP" ls -A /tmp) ]] || fail "/tmp is not empty"
pass "no change outside /run and /tmp, and /tmp is empty"

step "Stop within 10 s, then a restart is up to date"
started=$(date +%s)
"$DOCKER" stop -t 10 "$APP" >/dev/null
stopped=$(($(date +%s) - started))
((stopped < 10)) || fail "stop took $stopped s"
pass "stopped after $stopped s"
"$DOCKER" start "$APP" >/dev/null
wait_for_log "$APP" "^Next cycle: " 2
second=$(block "$APP" 2)
printf '%s\n' "$second"
expect_line "$second" "Sync: up to date with github:gary23w/f-ck_data_brokers@main (commit e75fc42)"
if grep -q '^new  ' <<<"$second"; then fail "second cycle reported new rows"; fi
pass "second cycle reports no new rows"
"$DOCKER" rm -f "$APP" >/dev/null
check=$("$DOCKER" run --rm --platform "$PLATFORM" -v "$SCRATCH/ae1:/data" \
    --entrypoint /usr/local/bin/python3 "$IMAGE" -c \
    'import sqlite3; print(sqlite3.connect("/data/databroker-shield.sqlite3").execute("PRAGMA integrity_check").fetchone()[0])')
[[ $check == ok ]] || fail "integrity check after stop: $check"
pass "database consistent after stop"

step "AE2: fake GitHub stopped"
start_fakes off
start_app ae2-mailbox
wait_for_log "$APP" "^Next cycle: "
waiting=$(block "$APP" 1)
printf '%s\n' "$waiting"
expect_prefix "$waiting" "Sync failed: request to https://api.github.com/"
expect_line "$waiting" "Scan waiting: no broker list yet; it runs after the first sync"
[[ $("$DOCKER" inspect -f '{{.State.Running}}' "$APP") == true ]] || fail "app stopped"
pass "app keeps running"
"$DOCKER" rm -f "$APP" >/dev/null
start_app ae2-none
wait_for_log "$APP" "^Next cycle: "
skipped=$(block "$APP" 1)
printf '%s\n' "$skipped"
expect_prefix "$skipped" "Sync failed: request to https://api.github.com/"
expect_line "$skipped" "Scan skipped: no mailbox is configured"
[[ $("$DOCKER" inspect -f '{{.State.Running}}' "$APP") == true ]] || fail "app stopped"
pass "app keeps running"
"$DOCKER" rm -f "$APP" >/dev/null

step "AE2: fake GitHub back, the app restarts and applies the sync"
start_fakes on
start_app ae2-mailbox
wait_for_log "$APP" "^Next cycle: "
applied=$(block "$APP" 1)
printf '%s\n' "$applied"
expect_line "$applied" "Sync: applied from github:gary23w/f-ck_data_brokers@main (commit e75fc42)"
expect_line "$applied" "Scan: done"
"$DOCKER" rm -f "$APP" >/dev/null

step "AE3: a start-time error stops the app with one line"
expect_stop ae3-interval \
    "options file /data/options.json: interval_hours must be a whole number from 1 to 168"
expect_stop ae3-password \
    "options file /data/options.json: mailbox_password may contain only printable ASCII characters without spaces; enter a Gmail app password without the spaces Google displays"
if grep -qaF "qzxv" "$SCRATCH/ae3-password"/*.sqlite3 2>/dev/null; then fail "password in database"; fi
"$DOCKER" run --rm --platform "$PLATFORM" -v "$SCRATCH/ae3-schema:/data" \
    --entrypoint /usr/local/bin/python3 "$IMAGE" -c \
    'import sqlite3; sqlite3.connect("/data/databroker-shield.sqlite3").execute("PRAGMA user_version = 99")'
expect_stop ae3-schema \
    "database schema version 99 is newer than this app supports (9); update the app"

step "Panel: answers within 10 s of the start while the fake GitHub holds the sync"
start_fakes slow
started=$(date +%s)
start_app panel
panel_client ingress ready --user "$USER_A"
answered=$(($(date +%s) - started))
((answered < 10)) || fail "panel answered after $answered s"
if "$DOCKER" logs "$APP" 2>&1 | grep -q '^Next cycle: '; then fail "first cycle already done"; fi
pass "panel answered $answered s after the start, during the first sync"
wait_for_log "$APP" "^Next cycle: "
panel_block=$(block "$APP" 1)
printf '%s\n' "$panel_block"
expect_line "$panel_block" "Sync: applied from github:gary23w/f-ck_data_brokers@main (commit e75fc42)"
expect_line "$panel_block" "Scan failed: login refused by the mail server"

step "Panel: a person from the CLI, then two HA users (AE1, AE3, AE4)"
seeded=$("$DOCKER" exec "$APP" /usr/local/bin/python3 -m databroker_shield \
    --db /data/databroker-shield.sqlite3 person add "$CLI_NAME")
[[ $seeded =~ ^Added\ person\ ([0-9]+):\  ]] || fail "CLI person not added: $seeded"
cli_person=${BASH_REMATCH[1]}
listed=$("$DOCKER" exec "$APP" /usr/local/bin/python3 -m databroker_shield \
    --db /data/databroker-shield.sqlite3 person list)
expect_line "$listed" "    no HA user"
pass "CLI person $cli_person has no HA user"
panel_client ingress checks --user-a "$USER_A" --user-b "$USER_B" \
    --cli-person "$cli_person" --cli-name "$CLI_NAME"
panel_client foreign foreign --user "$USER_A"

step "Panel: no secret and no -wal in /data while the app sleeps"
for file in "$SCRATCH/panel"/*; do
    [[ $(basename "$file") == options.json ]] && continue
    if grep -qaF -- "$SENTINEL" "$file"; then fail "sentinel in $(basename "$file")"; fi
done
pass "no sentinel in /data besides options.json"
files=$(cd "$SCRATCH/panel" && ls -A | tr '\n' ' ')
[[ $files == "databroker-shield.sqlite3 options.json " ]] || fail "/data during sleep: $files"
pass "/data during sleep: $files"

step "Panel: stop within 10 s with an idle connection open"
panel_client ingress -d hold >/dev/null
wait_for_log "$CLIENT" "holding" 1 60
started=$(date +%s)
"$DOCKER" stop -t 10 "$APP" >/dev/null
stopped=$(($(date +%s) - started))
((stopped < 10)) || fail "stop took $stopped s"
pass "stopped after $stopped s"
"$DOCKER" rm -f "$CLIENT" >/dev/null 2>&1 || true

step "Panel: the app log holds status blocks only"
panel_log=$("$DOCKER" logs "$APP" 2>&1)
if grep -nE 'GET |POST |HTTP/|Traceback|ui: unexpected' <<<"$panel_log"; then
    fail "request line, traceback or unexpected error in the app log"
fi
pass "no request line, traceback or unexpected error"
[[ $(grep -cxF "ha: no SUPERVISOR_TOKEN; sensors and notifications are off" <<<"$panel_log") == 1 ]] ||
    fail "not one line saying that sensors and notifications are off"
pass "without a token the log says once that sensors and notifications are off"
[[ $(grep -c '^Cycle started ' <<<"$panel_log") == 1 ]] || fail "not one cycle start"
[[ $(grep -c '^Next cycle: ' <<<"$panel_log") == 1 ]] || fail "not one cycle end"
[[ $(block "$APP" 1) == "$panel_block" ]] || fail "status block changed"
pass "one intact status block"
no_sentinel "$panel_log" "app log"
"$DOCKER" rm -f "$APP" >/dev/null

step "HA: the first cycle publishes the sensors and sends one notification (AE4)"
start_fakes on
start_app ha core
wait_for_log "$APP" "^Next cycle: "
ha_first=$(block "$APP" 1)
printf '%s\n' "$ha_first"
expect_line "$ha_first" "Scan: done"
expect_prefix "$ha_first" 'new  ca-1461  "33 Mile Radius LLC"  strong  mail.33mileradius.com  main'
# Both mails in the fake mailbox come from one broker, ca-1461.
core_check notify --message "Arbeits-Postfach: 1 neuer Broker" --brokers 1

step "HA: panel steps show on the sensors (AE1, AE2)"
seeded=$("$DOCKER" exec "$APP" /usr/local/bin/python3 -m databroker_shield \
    --db /data/databroker-shield.sqlite3 person add "$CLI_NAME")
[[ $seeded =~ ^Added\ person\ ([0-9]+):\  ]] || fail "CLI person not added: $seeded"
ha_cli_person=${BASH_REMATCH[1]}
panel_client ingress ha --user-a "$USER_A" --cli-name "$CLI_NAME" --control "$CONTROL"

step "HA: Core restarts and loses every state (AE3)"
core_check restart

step "HA: no secret in the log or /data, no -wal while idle (AE6)"
ha_log=$("$DOCKER" logs "$APP" 2>&1)
no_sentinel "$ha_log" "app log"
if grep -n '^ha: ' <<<"$ha_log"; then fail "a publisher line while Core answered"; fi
pass "no publisher line while Core answered"
for file in "$SCRATCH/ha"/*; do
    if grep -qaF -- "$TOKEN" "$file"; then fail "token in $(basename "$file")"; fi
    [[ $(basename "$file") == options.json ]] && continue
    if grep -qaF -- "$SENTINEL" "$file"; then fail "sentinel in $(basename "$file")"; fi
done
pass "no token in /data; no sentinel besides options.json"
waited=0
until [[ $(cd "$SCRATCH/ha" && ls -A | tr '\n' ' ') == "databroker-shield.sqlite3 options.json " ]]; do
    ((waited < 10)) || fail "/data while idle: $(cd "$SCRATCH/ha" && ls -A | tr '\n' ' ')"
    sleep 1
    waited=$((waited + 1))
done
pass "/data while idle: databroker-shield.sqlite3 options.json"

step "HA: stop within 10 s; a person is deleted while the app is stopped"
gone=$(core_check entity --name "$CLI_NAME")
started=$(date +%s)
"$DOCKER" stop -t 10 "$APP" >/dev/null
stopped=$(($(date +%s) - started))
((stopped < 10)) || fail "stop took $stopped s"
pass "stopped after $stopped s"
cli_on ha person delete "$ha_cli_person" >/dev/null
pass "CLI person $ha_cli_person deleted; its sensor $gone stays in Core"

step "HA: the second start falls into 60 s of 502 (AE2, AE3, AE4)"
mark=$(core_check mark)
core_check down --seconds 60
"$DOCKER" start "$APP" >/dev/null
wait_for_log "$APP" "^Next cycle: " 2
ha_second=$(block "$APP" 2)
printf '%s\n' "$ha_second"
expect_line "$ha_second" "Sync: up to date with github:gary23w/f-ck_data_brokers@main (commit e75fc42)"
expect_line "$ha_second" "Scan: done"
if "$DOCKER" logs "$APP" 2>&1 | grep -q '^ha: Home Assistant answers again'; then
    fail "Core answered before the second cycle ended"
fi
pass "the status block came while Core answered 502"
wait_for_log "$APP" "^ha: Home Assistant answers again$" 1 150
ha_log=$("$DOCKER" logs "$APP" 2>&1)
down_line="ha: Home Assistant does not answer (unavailable HTTP 502); sensors follow when it does"
[[ $(grep -cxF "$down_line" <<<"$ha_log") == 1 ]] || fail "not one line: $down_line"
pass "$down_line"
[[ $(grep -cxF "ha: Home Assistant answers again" <<<"$ha_log") == 1 ]] ||
    fail "not one line: ha: Home Assistant answers again"
pass "ha: Home Assistant answers again"
other=$(grep '^ha: ' <<<"$ha_log" | grep -vxF -e "$down_line" -e "ha: Home Assistant answers again" || true)
[[ -z $other ]] || fail "other publisher lines: $other"
pass "no other publisher line"
core_check recovery --since "$mark" --gone "$gone"
started=$(date +%s)
"$DOCKER" stop -t 10 "$APP" >/dev/null
stopped=$(($(date +%s) - started))
((stopped < 10)) || fail "stop took $stopped s"
pass "stopped after $stopped s"

step "HA: every request the fake Core recorded (AE4, AE6)"
core_check final --since "$mark" \
    --absent "$ADDRESS" --absent "$USER_NAME" --absent "$USER_A" --absent "$USER_B" \
    --absent example.org --absent ca-1461 --absent "33 Mile Radius"
no_sentinel "$("$DOCKER" logs "$APP" 2>&1)" "app log"

step "HA: a Core that answers 405 to DELETE gets the deleted person's sensor blanked (RR1)"
listed=$(cli_on ha person list)
[[ $listed =~ ^([0-9]+)\ \ ([^$'\n']+) ]] || fail "no person left: $listed"
blank_person=${BASH_REMATCH[1]}
blank_name=${BASH_REMATCH[2]}
blank=$(core_check entity --name "$blank_name")
cli_on ha person delete "$blank_person" >/dev/null
pass "person $blank_person deleted while the app is stopped; its sensor $blank stays in Core"
core_check refuse-delete --status 405
mark=$(core_check mark)
"$DOCKER" start "$APP" >/dev/null
wait_for_log "$APP" "^Next cycle: " 3
remove_line="ha: could not remove a sensor (rejected HTTP 405)"
wait_for_log "$APP" "^$remove_line\$" 1 30
core_check blanked --since "$mark" --entity "$blank" --name "$blank_name"
ha_log=$("$DOCKER" logs "$APP" 2>&1)
[[ $(grep -cxF "$remove_line" <<<"$ha_log") == 1 ]] || fail "not one line: $remove_line"
pass "$remove_line"
other=$(grep '^ha: ' <<<"$ha_log" |
    grep -vxF -e "$down_line" -e "ha: Home Assistant answers again" -e "$remove_line" || true)
[[ -z $other ]] || fail "other publisher lines: $other"
pass "no other publisher line"
no_sentinel "$ha_log" "app log"
started=$(date +%s)
"$DOCKER" stop -t 10 "$APP" >/dev/null
stopped=$(($(date +%s) - started))
((stopped < 10)) || fail "stop took $stopped s"
pass "stopped after $stopped s"
"$DOCKER" rm -f "$APP" >/dev/null

step "AE5: a first cycle during 502 notifies once Core answers again"
# A fresh fake records from zero; the window stays open until the cycle's pass met it.
start_fakes on
core_check down --seconds 600
start_app ae5 core
wait_for_log "$APP" "^Next cycle: "
ae5_first=$(block "$APP" 1)
printf '%s\n' "$ae5_first"
expect_line "$ae5_first" "Scan: done"
expect_prefix "$ae5_first" 'new  ca-1461  "33 Mile Radius LLC"  strong  mail.33mileradius.com  main'
core_check pending --message "Arbeits-Postfach: 1 neuer Broker"
wait_for_log "$APP" "^ha: Home Assistant answers again$" 1 30
ae5_log=$("$DOCKER" logs "$APP" 2>&1)
[[ $(grep -cxF "$down_line" <<<"$ae5_log") == 1 ]] || fail "not one line: $down_line"
pass "$down_line"
[[ $(grep -cxF "ha: Home Assistant answers again" <<<"$ae5_log") == 1 ]] ||
    fail "not one line: ha: Home Assistant answers again"
pass "ha: Home Assistant answers again"
other=$(grep '^ha: ' <<<"$ae5_log" | grep -vxF -e "$down_line" -e "ha: Home Assistant answers again" || true)
[[ -z $other ]] || fail "other publisher lines: $other"
pass "no other publisher line"
no_sentinel "$ae5_log" "app log"
started=$(date +%s)
"$DOCKER" stop -t 10 "$APP" >/dev/null
stopped=$(($(date +%s) - started))
((stopped < 10)) || fail "stop took $stopped s"
pass "stopped after $stopped s"
core_check once --message "Arbeits-Postfach: 1 neuer Broker"
"$DOCKER" rm -f "$APP" >/dev/null

# The card lines and the version are the plan's (KTD11) and config.yaml's.
installed_line='card: dashboard card installed; reload the browser to find it under "Add card"'
current_line="card: dashboard card is up to date"
removed_line="card: dashboard card removed"
yaml_line="card: dashboards use YAML resources; the card cannot be added automatically"
safe_line="card: Home Assistant runs in safe mode; the card waits"
card_version=$(sed -n 's/^version: "\(.*\)"$/\1/p' "$APP_DIR/config.yaml")
[[ -n $card_version ]] || fail "no version in config.yaml"

step "Card: the first start installs the dashboard card (AE1, AE11)"
# One fresh fake for the whole section: its resource list outlives every start.
start_fakes on
core_check card-seed
mark=$(core_check ws-mark)
card_start "$installed_line"
core_check card-installed --since "$mark" --version "$card_version"
card_stop "$installed_line"

step "Card: a restart sends no resource command (AE2)"
mark=$(core_check ws-mark)
card_start "$current_line"
core_check card-quiet --since "$mark" --version "$card_version"
card_stop "$current_line"

step "Card: a start with the option off removes the resource (AE4, AE11)"
make_data card none ', "dashboard_card": false'
mark=$(core_check ws-mark)
card_start "$removed_line"
core_check card-removed --since "$mark"
card_stop "$removed_line"

step "Card: YAML resources get one log line and one notification (AE5)"
make_data card none
core_check yaml on
mark=$(core_check ws-mark)
card_start "$yaml_line"
core_check card-yaml --since "$mark"
card_stop "$yaml_line"
core_check yaml off

step "Card: safe mode waits, and the next try installs the card (AE7)"
core_check safe on
mark=$(core_check ws-mark)
card_start "$safe_line"
core_check card-safe --since "$mark" --version "$card_version"
wait_for_log "$APP" "^$installed_line\$" 1 30
card_stop "$safe_line"$'\n'"$installed_line"

step "Card: the token only in the auth message and Authorization headers (AE9, AE11)"
core_check card-secrets

# Every send line the plan allows (KTD13); the paused line's time is checked below.
send_on_3="send: on, at most 3 mails a day"
send_on_10="send: on, at most 10 mails a day"
paused_pattern='^send: paused until [0-9T:+-]* (quota)$'

step "Send: a code confirms the address, two letters go out at a limit of 3 (AE1, AE3, AE4)"
# A fresh fake records from zero. The sender waits 60 to 120 s between two mails,
# so this step takes four to seven minutes.
start_fakes on
start_app send core
panel_client ingress ready --user "$USER_A"
send_check letters --user "$USER_A"
send_log=$("$DOCKER" logs "$APP" 2>&1)
[[ $(grep '^send: ' <<<"$send_log") == "$send_on_3" ]] || fail "send lines are not: $send_on_3"
pass "$send_on_3"

step "Send: restarted at a limit of 10, the next letter meets 550 5.4.5 and pauses (AE5)"
"$DOCKER" stop -t 10 "$APP" >/dev/null
make_data send mailbox "$SEND_OPTIONS, \"daily_send_limit\": 10"
send_check script --reply "550 5.4.5 daily sending quota exceeded"
"$DOCKER" start "$APP" >/dev/null
wait_for_log "$APP" "^$send_on_10\$" 1 120
wait_for_log "$APP" "$paused_pattern" 1 120
send_check paused
paused_line=$("$DOCKER" logs "$APP" 2>&1 | grep "$paused_pattern")
pass "$paused_line"

step "Send: the pause holds across a restart (AE5)"
"$DOCKER" stop -t 10 "$APP" >/dev/null
# No scripted answer is left, so a letter that went out now would be taken; and
# Core forgets every state, so the app has to publish the pause again.
send_check script
send_check clear
mark=$(send_check mark)
"$DOCKER" start "$APP" >/dev/null
wait_for_log "$APP" "$paused_pattern" 2 120
send_check held --since "$mark"
held_lines=$("$DOCKER" logs "$APP" 2>&1 | grep "$paused_pattern")
[[ $held_lines == "$paused_line"$'\n'"$paused_line" ]] || {
    printf '%s\n' "$held_lines" >&2
    fail "the restart did not log the same pause"
}
pass "the restart logged the same pause: $paused_line"

step "Send: the password, the token and the code only where they belong (AE8)"
"$DOCKER" stop -t 10 "$APP" >/dev/null
"$DOCKER" logs "$APP" >"$SCRATCH/send-log/app.log" 2>&1
send_log=$(<"$SCRATCH/send-log/app.log")
# The first pass after the second restart meets the pause, so no "on" line comes.
expected=$(printf '%s\n' "$send_on_3" "$send_on_10" "$paused_line" "$paused_line")
[[ $(grep '^send: ' <<<"$send_log") == "$expected" ]] || {
    grep '^send: ' <<<"$send_log" >&2
    fail "other send lines than the plan's"
}
pass "the send lines are the plan's and name no person, address or broker"
no_sentinel "$send_log" "app log"
send_check secrets --user-name "$USER_NAME" --hostname "$APP_HOST"
for file in "$SCRATCH/send"/*; do
    if grep -qaF -- "$TOKEN" "$file"; then fail "token in $(basename "$file")"; fi
    [[ $(basename "$file") == options.json ]] && continue
    if grep -qaF -- "$SENTINEL" "$file"; then fail "sentinel in $(basename "$file")"; fi
done
pass "no token in /data; no sentinel besides options.json"

step "Replies: a deleted answer and a 5.2.2 bounce reach the panel and the sensors (AE1, AE5)"
# The app is stopped and the fake still holds both letters. The pause holds, so
# the restart sends nothing; its cycle's scan reads the two mails.
bounced=$(replies_check inject)
pass "a reply to the first letter and a report on the second, arrived $bounced"
"$DOCKER" start "$APP" >/dev/null
replies_check outcomes --user "$USER_A" --bounced "$bounced"

step "Replies: no word of either mail in /data or the app log (AE1)"
"$DOCKER" stop -t 10 "$APP" >/dev/null
"$DOCKER" logs "$APP" >"$SCRATCH/send-log/app.log" 2>&1
no_sentinel "$(<"$SCRATCH/send-log/app.log")" "app log"
replies_check stored
"$DOCKER" rm -f "$APP" >/dev/null

printf '\nSmoke run passed.\n'
