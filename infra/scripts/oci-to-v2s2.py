#!/usr/bin/env python3
"""Rewrite an OCI image manifest (stdin) to a Docker v2-schema-2 manifest (stdout).

SageMaker rejects the OCI image manifest media type that the local Docker
(BuildKit + containerd image store, no buildx) produces:

    Unsupported manifest media type application/vnd.oci.image.manifest.v1+json

The two formats are byte-compatible for a single-platform image -- only the
descriptor *labels* differ. This relabels the manifest and the config
descriptor to their Docker equivalents (and normalizes any OCI gzip layer
type), leaving every digest and size untouched, so the rewritten manifest
references the exact same blobs already uploaded to ECR. Re-registering it via
`aws ecr put-image` needs no blob re-upload. This is precisely what
`skopeo copy --format v2s2` does, without needing skopeo installed.

Only single image manifests are supported; a manifest list / OCI image index
(multi-arch) is rejected -- the worker image is single-arch (linux/amd64).
"""
import json
import sys

OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_INDEX = "application/vnd.oci.image.index.v1+json"
OCI_CONFIG = "application/vnd.oci.image.config.v1+json"
OCI_LAYER_GZIP = "application/vnd.oci.image.layer.v1.tar+gzip"
OCI_LAYER = "application/vnd.oci.image.layer.v1.tar"

DOCKER_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
DOCKER_CONFIG = "application/vnd.docker.container.image.v1+json"
DOCKER_LAYER_GZIP = "application/vnd.docker.image.rootfs.diff.tar.gzip"
DOCKER_LAYER = "application/vnd.docker.image.rootfs.diff.tar"

LAYER_MAP = {OCI_LAYER_GZIP: DOCKER_LAYER_GZIP, OCI_LAYER: DOCKER_LAYER}


def main() -> int:
    m = json.load(sys.stdin)

    mt = m.get("mediaType")
    if mt == OCI_INDEX or "manifest.list" in (mt or ""):
        print(
            "refusing to convert a multi-arch image index; the worker image "
            "must be a single linux/amd64 manifest",
            file=sys.stderr,
        )
        return 2
    if "config" not in m or "layers" not in m:
        print("input is not an image manifest (no config/layers)", file=sys.stderr)
        return 2

    config = dict(m["config"])
    if config.get("mediaType") in (OCI_CONFIG, None):
        config["mediaType"] = DOCKER_CONFIG
    config.pop("annotations", None)

    layers = []
    for layer in m["layers"]:
        layer = dict(layer)
        layer["mediaType"] = LAYER_MAP.get(layer.get("mediaType"), layer.get("mediaType"))
        layer.pop("annotations", None)
        layers.append(layer)

    # Docker v2s2 defines exactly these top-level fields; drop OCI-only extras
    # (annotations, artifactType, subject) that a strict pull could reject.
    out = {
        "schemaVersion": 2,
        "mediaType": DOCKER_MANIFEST,
        "config": config,
        "layers": layers,
    }
    json.dump(out, sys.stdout, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
