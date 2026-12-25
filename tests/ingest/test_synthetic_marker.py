"""A synthetic session says so (design spec `2026-12-23-ni-checks-design.md` section 3): in its manifest, by the
generator, and in the database, by landing."""

from __future__ import annotations

import pytest

from tests.identities import new_animal
from wl_xsavefile.contracts.manifest import SessionManifest
from wl_xsavefile.contracts.paths import SessionLayout


@pytest.mark.parametrize("synthetic", [True, False])
def test_landing_stores_what_the_manifest_says(tmp_path, dj_conn, prefix, synthetic):
    from wl_xsavefile import daemon
    from wl_xsavefile.ingest import landing
    from wl_xsavefile.ingest.watcher import scan_once
    from wl_xsavefile.schema import ingest, pipeline
    from wl_xsavefile.synth.recipe import CI_RECIPE
    from wl_xsavefile.synth.session import generate_session

    daemon.activate_all(prefix=prefix)
    recipe = CI_RECIPE.model_copy(update={"subject": new_animal().subject, "systems": ("syncbox",)})
    generate_session(tmp_path, recipe)
    path = SessionLayout(tmp_path, recipe.session_id).manifest_path
    written = path.read_text(encoding="utf-8")
    assert SessionManifest.from_yaml(written).synthetic is True
    if not synthetic:
        path.write_text("".join(line for line in written.splitlines(True) if not line.startswith("synthetic:")),
                        encoding="utf-8")
    manifest = SessionManifest.from_yaml(path.read_text(encoding="utf-8"))
    assert manifest.synthetic is synthetic, "a manifest that does not say is not synthetic"
    scan_once(tmp_path, prefix=prefix)
    key = landing.manifest_session_key(manifest)
    assert (ingest.Ingestion & key).fetch1("synthetic") == int(synthetic)
    (pipeline.Session & key).delete(prompt=False)


def test_a_synthetic_kiosk_says_so_too(tmp_path):
    from wl_xsavefile.contracts.paths import MANIFEST_FILENAME
    from wl_xsavefile.synth.kiosk import KIOSK_SPEC, write_kiosk_session

    write_kiosk_session(tmp_path, KIOSK_SPEC)
    manifests = [SessionManifest.from_yaml(path.read_text(encoding="utf-8"))
                 for path in tmp_path.rglob(MANIFEST_FILENAME)]
    assert manifests and all(manifest.synthetic for manifest in manifests)
