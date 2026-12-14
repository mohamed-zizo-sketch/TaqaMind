#!/usr/bin/env bash
# Run after the guarded 0015 round trip, on the disposable Ubuntu runner only.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_OS:-}" = Linux
umask 077
lab="$RUNNER_TEMP/bakery-ci"
mkdir "$lab"
pids=()
finish() {
  docker rm -fv taqamind-ci-clam >/dev/null 2>&1 || true
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  for pid in "${pids[@]}"; do wait "$pid" || true; done
}
trap finish EXIT
python -m scripts.ci_browser prepare
# Only the private socket directory is mounted. The database and lab files
# are inaccessible to the isolated scanner. Use the bundled signature database.
mkdir "$lab/av"
docker run -d --name taqamind-ci-clam --network none --cap-drop ALL \
  --security-opt no-new-privileges --user "$(id -u):$(id -g)" \
  -v "$lab/av:/socket" --entrypoint /bin/sh clamav/clamav:stable -ec '
    printf "%s\n" "Foreground yes" "DatabaseDirectory /var/lib/clamav" \
      "LocalSocket /socket/clamd.sock" "LocalSocketMode 600" \
      "StreamMaxLength 8M" "MaxFileSize 8M" "AlertExceedsMax yes" > /tmp/qa.conf
    exec clamd --config-file=/tmp/qa.conf'
docker inspect -f '{{.Image}}' taqamind-ci-clam
for i in {1..90}; do
  if test -S "$lab/av/clamd.sock"; then break; fi
  if test "$(docker inspect -f '{{.State.Running}}' taqamind-ci-clam)" != true; then
    docker logs taqamind-ci-clam | tail -15
    exit 1
  fi
  sleep 1
done
test -S "$lab/av/clamd.sock"
python -m scripts.ci_browser scan-check
# Trust an ephemeral test CA only in this browser's scratch home.
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=TaqaMind CI temporary CA' \
  -addext 'basicConstraints=critical,CA:TRUE' -keyout "$lab/ca.key" -out "$lab/ca.crt" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj '/CN=127.0.0.1' \
  -keyout "$lab/server.key" -out "$lab/server.csr" 2>/dev/null
printf '%s\n' 'subjectAltName=IP:127.0.0.1' 'extendedKeyUsage=serverAuth' 'basicConstraints=CA:FALSE' > "$lab/extensions"
openssl x509 -req -in "$lab/server.csr" -CA "$lab/ca.crt" -CAkey "$lab/ca.key" \
  -CAcreateserial -days 1 -extfile "$lab/extensions" -out "$lab/server.crt"
rm "$lab/ca.key"
for db in "$lab/home/.pki/nssdb" "$lab/home/.local/share/pki/nssdb"; do
  mkdir -p "$db"
  certutil -N --empty-password -d "sql:$db"
  certutil -A -d "sql:$db" -n ci-loopback -t 'C,,' -i "$lab/ca.crt"
done
# No migration, admin or checkout credentials inherited by the services.
for service in scanner worker api; do
  env -i PATH="$PATH" HOME="$HOME" RUNNER_TEMP="$RUNNER_TEMP" GITHUB_ACTIONS=true \
    PYTHONUTF8=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    python -m scripts.ci_browser "$service" > "$lab/$service.log" 2>&1 &
  pids+=("$!")
done
for i in {1..100}; do
  for pid in "${pids[@]}"; do
    if ! kill -0 "$pid"; then
      grep -hE '^[[:alnum:]_.]+(Error|Exception):' "$lab"/*.log | cut -d: -f1 || true
      exit 1
    fi
  done
  if curl --silent --fail --cacert "$lab/ca.crt" https://127.0.0.1:4199/api/v1/health/live >/dev/null; then
    break
  fi
  sleep 1
done
curl --fail --silent --show-error --cacert "$lab/ca.crt" https://127.0.0.1:4199/api/v1/health/ready >/dev/null
env -i PATH="$PATH" HOME="$lab/home" PLAYWRIGHT_BROWSERS_PATH="$PLAYWRIGHT_BROWSERS_PATH" \
  TQ_BROWSER_LAB="$lab" node frontend/verification/live-journey.mjs
