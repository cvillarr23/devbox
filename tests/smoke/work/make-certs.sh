#!/usr/bin/env bash
# Fake corporate CA and a server certificate for fake.internal, for tests/smoke/work/compose.ci.yaml.
#   tests/smoke/work/make-certs.sh DIR  -> DIR/{ca.pem,server.pem,server.key}
set -euo pipefail
dir=$1
mkdir -p "$dir"
cd "$dir"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=Devbox CI Fake Corporate CA' \
  -keyout ca.key -out ca.pem \
  -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj '/CN=fake.internal' -keyout server.key -out server.csr 2>/dev/null
printf '%s\n' 'subjectAltName=DNS:fake.internal' 'extendedKeyUsage=serverAuth' \
  'keyUsage=critical,digitalSignature,keyEncipherment' 'authorityKeyIdentifier=keyid' > server.ext
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 2 \
  -extfile server.ext -out server.pem 2>/dev/null
# Containers run as UID 1000; this throwaway key only ever serves the CI check.
chmod 644 ca.pem server.pem server.key
rm -f ca.key server.csr server.ext ca.srl
