#!/usr/bin/env bash
# Runs nginx.conf in the image the Dockerfile ships and checks what a browser gets across an update:
# a script the new build no longer has is a 404, not the app's page, and the page itself is never
# reused without asking. Needs docker, openssl and curl.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
image="$(sed -nE 's/^FROM (nginx:[^ ]+).*/\1/p' "${here}/Dockerfile")"
work="$(mktemp -d)"
name="arm-ui-nginx-test-$$"
trap 'docker rm -f "${name}" >/dev/null 2>&1 || true; rm -rf "${work}"' EXIT

mkdir -p "${work}/html/_app/immutable" "${work}/html/docs-data" "${work}/tls"
echo '<html>app</html>' > "${work}/html/index.html"
echo 'export {}' > "${work}/html/_app/immutable/live.js"
echo '{"version":"1"}' > "${work}/html/_app/version.json"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
    -keyout "${work}/tls/tls.key" -out "${work}/tls/tls.crt" 2>/dev/null
cp "${work}/tls/tls.crt" "${work}/tls/arm-ca.crt"
chmod -R a+rX "${work}"

docker run -d --name "${name}" --add-host arm-backend:127.0.0.1 -p 127.0.0.1::443 \
    -v "${here}/nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
    -v "${work}/html:/usr/share/nginx/html:ro" -v "${work}/tls:/etc/ssl/arm:ro" "${image}" >/dev/null
base="https://$(docker port "${name}" 443/tcp | head -n1)"
curl -sk --retry 20 --retry-delay 1 --retry-all-errors -o /dev/null "${base}/" \
    || { docker logs "${name}" >&2; exit 1; }

failed=0
# check <path> <status> <content type> <cache-control>
check() {
    local got want="$2 $3 $4"
    got="$(curl -sk -o /dev/null -w '%{http_code} %{content_type} %header{cache-control}' "${base}$1")"
    if [[ "${got}" == "${want}" ]]; then
        echo "ok   - $1: ${got}"
    else
        echo "FAIL - $1: got '${got}', want '${want}'"
        failed=1
    fi
}

check /_app/immutable/live.js 200 application/javascript max-age=31536000
check /_app/immutable/gone.js 404 text/html ""
check /_app/version.json 200 application/json no-cache
check /_app/gone.json 404 text/html ""
check / 200 text/html no-cache
check /settings 200 text/html no-cache

for path in / /_app/immutable/live.js /_app/version.json; do
    headers="$(curl -skI "${base}${path}")"
    if grep -qi '^content-security-policy:' <<<"${headers}" && grep -qi '^x-content-type-options: nosniff' <<<"${headers}"; then
        echo "ok   - ${path}: keeps the security headers"
    else
        echo "FAIL - ${path}: lost the security headers"
        failed=1
    fi
done
exit "${failed}"
