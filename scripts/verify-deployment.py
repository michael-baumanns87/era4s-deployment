#!/usr/bin/env python3
"""Wait until the NAS stack really runs APP_IMAGE, using the Portainer API.

Portainer's GitOps webhook only queues a redeployment and returns immediately,
so a successful webhook call does not prove that the stack changed. This script
polls the Docker containers of the Portainer environment until the era4s `app`
container runs the expected image tag and is healthy, and no container of an
older era4s image is still running. It exits non-zero on timeout.

Required environment: APP_IMAGE, PORTAINER_URL, PORTAINER_API_KEY,
PORTAINER_ENDPOINT_ID. Optional: DEPLOY_VERIFY_TIMEOUT (seconds, default 600),
PORTAINER_INSECURE_TLS=true for a self-signed Portainer certificate.
"""
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

POLL_SECONDS = 15


def require(name):
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is not configured; cannot verify that the stack was updated")
    return value


def normalize(image):
    """docker.io/michaelbaumanns/era4s:tag -> michaelbaumanns/era4s:tag"""
    for prefix in ("docker.io/", "index.docker.io/"):
        if image.startswith(prefix):
            return image[len(prefix):]
    return image


def main():
    expected = normalize(require("APP_IMAGE"))
    base = require("PORTAINER_URL").rstrip("/")
    api_key = require("PORTAINER_API_KEY")
    endpoint = require("PORTAINER_ENDPOINT_ID")
    if not endpoint.isdigit():
        sys.exit("PORTAINER_ENDPOINT_ID must be numeric")
    timeout = int(os.environ.get("DEPLOY_VERIFY_TIMEOUT", "600"))
    repo = expected.rsplit(":", 1)[0]

    ctx = ssl.create_default_context()
    if os.environ.get("PORTAINER_INSECURE_TLS") == "true":
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

    filters = json.dumps({"label": ["com.docker.compose.service=app"]})
    url = (f"{base}/api/endpoints/{endpoint}/docker/containers/json"
           f"?all=1&filters={urllib.parse.quote(filters)}")
    request = urllib.request.Request(url, headers={"X-API-Key": api_key})

    deadline = time.monotonic() + timeout
    last = None
    while True:
        try:
            with urllib.request.urlopen(request, context=ctx, timeout=20) as response:
                containers = json.load(response)
        except urllib.error.HTTPError as err:
            if err.code in (401, 403, 404):
                sys.exit(f"Portainer API returned HTTP {err.code}; check PORTAINER_API_KEY "
                         "and PORTAINER_ENDPOINT_ID")
            containers, status = None, f"Portainer API returned HTTP {err.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            containers, status = None, f"Portainer API not reachable: {err}"

        if containers is not None:
            era4s = [c for c in containers
                     if normalize(c.get("Image", "")).rsplit(":", 1)[0] == repo]
            new = [c for c in era4s if normalize(c.get("Image", "")) == expected]
            old_running = [c for c in era4s
                           if c not in new and c.get("State") == "running"]
            healthy_new = [c for c in new if c.get("State") == "running"
                           and "(healthy)" in c.get("Status", "")]

            if healthy_new and not old_running:
                print(f"Stack updated: app runs {expected} ({healthy_new[0].get('Status')})")
                return
            status = "; ".join(
                f"{normalize(c.get('Image', '?')).rsplit(':', 1)[-1]}: {c.get('Status', c.get('State'))}"
                for c in era4s) or "no era4s app container found"

        if status != last:
            print(f"Waiting for stack update: {status}", flush=True)
            last = status
        if time.monotonic() >= deadline:
            sys.exit(f"Stack did not run {expected} healthily within {timeout}s; "
                     f"last state: {status}")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
