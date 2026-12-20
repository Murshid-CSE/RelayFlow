#!/usr/bin/env bash
# Disposable, offline lab PKI. Do not reuse this shared lab directory in production.
set -euo pipefail
umask 077
dir=${1:?Usage: bash scripts/certs.sh NEW_DIRECTORY}
mkdir -m 700 -- "$dir"
cd -- "$dir"
trap 'rm -f ca.key server.csr client.csr server.ext client.ext' EXIT
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 30 \
    -subj '/CN=RelayFlow local lab CA' -keyout ca.key -out ca.crt \
    -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign'
issue() {
    local role=$1 name=$2 purpose=$3 serial=$4
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
        -subj "/CN=$name" -keyout "$role.key" -out "$role.csr"
    printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
        "extendedKeyUsage=$purpose" "subjectAltName=DNS:$name" > "$role.ext"
    openssl x509 -req -in "$role.csr" -CA ca.crt -CAkey ca.key -set_serial "$serial" \
        -days 14 -sha256 -extfile "$role.ext" -out "$role.crt"
}
issue server localhost serverAuth 1
issue client relay-client clientAuth 2
openssl verify -CAfile ca.crt -purpose sslserver server.crt
openssl verify -CAfile ca.crt -purpose sslclient client.crt
