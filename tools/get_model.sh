#!/bin/bash
# Downloads the AI model used in the tests (2.5 GB) from Docker Hub and checks it. No account needed.
set -euo pipefail
out="${1:-model/qwen3-4b.gguf}"
repository=ai/qwen3 tag=4b-instruct-2507-q4_K_M hub=https://registry-1.docker.io/v2
mkdir -p "$(dirname "$out")"
token=$(curl -fsS "https://auth.docker.io/token?service=registry.docker.io&scope=repository:$repository:pull" |
        python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
digest=$(curl -fsS -H "Authorization: Bearer $token" -H "Accept: application/vnd.oci.image.manifest.v1+json" \
         "$hub/$repository/manifests/$tag" |
         python3 -c 'import json,sys; print(max(json.load(sys.stdin)["layers"], key=lambda x: x["size"])["digest"])')
[ "$digest" = sha256:3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597 ] || echo "Note: the model has changed since the published tests."
curl -fL -sS -H "Authorization: Bearer $token" "$hub/$repository/blobs/$digest" -o "$out"
echo "${digest#sha256:}  $out" | sha256sum -c
