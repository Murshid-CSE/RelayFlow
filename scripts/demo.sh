#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
bin=$(realpath -- "${1:-$repo/build}")
lab=$(mktemp -d -t relay-demo-XXXXXXXX)
server_pid=""
client_pid=""
cleanup() {
    local status=$?
    if [[ -n $client_pid ]]; then kill "$client_pid" 2>/dev/null || true; wait "$client_pid" 2>/dev/null || true; fi
    if [[ -n $server_pid ]]; then kill "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true; fi
    if (( status != 0 )); then
        for log in "$lab"/*.log; do [[ ! -f $log ]] || tail -n 15 -- "$log" >&2; done
    fi
    rm -rf -- "$lab"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -- "$lab/in" "$lab/out"
bash "$repo/scripts/certs.sh" "$lab/certs" >"$lab/certs.log" 2>&1
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
dd if=/dev/urandom of="$lab/in/sample.bin" bs=1M count=6 status=none
server=("$bin/relay-server" --root "$lab/out" --certs "$lab/certs" --port "$port")
client=("$bin/relay-client" --root "$lab/in" --certs "$lab/certs" --port "$port" --file sample.bin)
wait_event() {
    local pid=$1 file=$2 marker=$3
    for _ in {1..320}; do
        if grep -qF -- "$marker" "$file"; then return 0; fi
        kill -0 "$pid" 2>/dev/null || return 1
        sleep .025
    done
    return 1
}
"${server[@]}" 2>"$lab/first-server.log" &
server_pid=$!
wait_event "$server_pid" "$lab/first-server.log" '"event":"ready"'
"${client[@]}" --chunk 65536 --pause-ms 50 --retries 0 \
    2>"$lab/first-client.log" >"$lab/first-client.out" &
client_pid=$!
wait_event "$client_pid" "$lab/first-client.log" '"event":"progress"'
echo "A verified checkpoint exists. Simulating sudden server exit."
grep -m1 -F '"event":"progress"' "$lab/first-client.log"
kill -KILL "$server_pid"
wait "$server_pid" 2>/dev/null || true
server_pid=""
if wait "$client_pid"; then echo "The interruption arrived too late" >&2; exit 1; fi
client_pid=""
test ! -e "$lab/out/sample.bin"

"${server[@]}" 2>"$lab/restarted-server.log" &
server_pid=$!
wait_event "$server_pid" "$lab/restarted-server.log" '"event":"ready"'
echo "Restarting the upload with adaptive chunk sizing."
"${client[@]}" --adaptive 2>"$lab/restarted-client.log" >"$lab/restarted-client.out"
grep -m1 -F '"event":"resume"' "$lab/restarted-client.log"
cat "$lab/restarted-client.out"
cmp -- "$lab/in/sample.bin" "$lab/out/sample.bin"
sha256sum -- "$lab/in/sample.bin" "$lab/out/sample.bin"
echo "Recovery verified. Both files match byte for byte."
