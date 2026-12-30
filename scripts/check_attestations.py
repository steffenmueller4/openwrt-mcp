#!/usr/bin/env python3
"""Check that an OCI layout holds an SBOM and provenance for every platform.

Usage: check_attestations.py <oci-layout-dir> <platform>...

The directory is what `docker buildx build --sbom=true --provenance=mode=max
--output type=oci,dest=<dir>,tar=false` writes. BuildKit stores the attestations
as extra manifests in the image index (platform unknown/unknown), each pointing
at the image manifest it describes through the `vnd.docker.reference.digest`
annotation; every layer of one is an in-toto statement whose predicate type is
annotated. Exits 1 when a listed platform is missing or lacks either attestation.
"""

import json
import pathlib
import sys

SBOM = "https://spdx.dev/Document"
PROVENANCE_PREFIX = "https://slsa.dev/provenance/"


def attestations_per_platform(root: pathlib.Path) -> dict[str, set[str]]:
    """Map each image platform ("linux/amd64") to the predicate types attested for it."""

    def blob(digest):
        algorithm, value = digest.split(":", 1)
        return json.loads((root / "blobs" / algorithm / value).read_text())

    manifests = []
    for entry in json.loads((root / "index.json").read_text())["manifests"]:
        if entry["mediaType"].endswith("image.index.v1+json"):
            manifests += blob(entry["digest"])["manifests"]
        else:
            manifests.append(entry)

    platforms = {
        m["digest"]: f"{m['platform']['os']}/{m['platform']['architecture']}"
        for m in manifests
        if m.get("platform", {}).get("os") not in (None, "unknown")
    }
    predicates = {platform: set() for platform in platforms.values()}
    for m in manifests:
        annotations = m.get("annotations", {})
        described = annotations.get("vnd.docker.reference.digest")
        if annotations.get("vnd.docker.reference.type") != "attestation-manifest":
            continue
        if described not in platforms:
            continue
        for layer in blob(m["digest"])["layers"]:
            predicate = layer.get("annotations", {}).get("in-toto.io/predicate-type", "")
            predicates[platforms[described]].add(predicate)
    return predicates


def main(root: pathlib.Path, wanted: list[str]) -> int:
    """Print the attestations of each wanted platform; 1 if any is missing."""
    predicates = attestations_per_platform(root)
    failed = False
    for platform in wanted:
        found = predicates.get(platform)
        if found is None:
            print(f"::error::Build output has no image for {platform}")
            failed = True
            continue
        has_sbom = SBOM in found
        has_provenance = any(p.startswith(PROVENANCE_PREFIX) for p in found)
        print(
            f"{platform}: sbom={'yes' if has_sbom else 'NO'} "
            f"provenance={'yes' if has_provenance else 'NO'}"
        )
        if not (has_sbom and has_provenance):
            print(f"::error::{platform} is missing its SBOM or provenance attestation")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(main(pathlib.Path(sys.argv[1]), sys.argv[2:]))
