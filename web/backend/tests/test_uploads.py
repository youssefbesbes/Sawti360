"""A5 · upload rules and routes (port of web/server/uploads.test.ts)."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone

import pytest

from helpers import subset
from sawti_api.core.canonical import sha256_hex
from sawti_api.errors import ApiError
from sawti_api.storage import assert_own_path, plan_upload

ACC = "0b9c0a39-7b0e-4f4a-9a43-2f1c1c1c1c1c"
NOW = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
MS = int(NOW.timestamp() * 1000)


def test_builds_the_paths_of_api_md():
    assert plan_upload(kind="audio", account_id=ACC, project_id="v_abc", content_type="audio/ogg", size=200_000) == {"bucket": "media", "path": f"{ACC}/v_abc/audio.ogg", "contentType": "audio/ogg"}
    assert plan_upload(kind="frame", account_id=ACC, project_id="v_abc", content_type="image/jpeg", size=30_000, t=12000)["path"] == f"{ACC}/v_abc/frames/12000.jpg"
    assert plan_upload(kind="original", account_id=ACC, project_id="v_abc", content_type="video/mp4", size=9_000_000)["path"] == f"{ACC}/v_abc/original.mp4"
    assert subset(plan_upload(kind="dossier", account_id=ACC, project_id="v_abc", character_key="jeddi", content_type="application/pdf", size=100, sha256="a" * 64), {"bucket": "dossiers", "path": f"{ACC}/v_abc/jeddi/{'a' * 64}.pdf"})
    assert plan_upload(kind="sample", account_id=ACC, content_type="audio/webm;codecs=opus", size=100, now=NOW) == {"bucket": "samples", "path": f"{ACC}/sample-{MS}.webm", "contentType": "audio/webm"}
    assert plan_upload(kind="sample", account_id="public", consent_id="c1", content_type="audio/wav", size=100, now=NOW)["path"] == f"public/c1/sample-{MS}.wav"
    # An imported .webm is labelled « video/webm » by the browser: same container, relabelled for the bucket.
    assert subset(plan_upload(kind="sample", account_id="public", consent_id="c1", content_type="video/webm", size=100, now=NOW), {"contentType": "audio/webm", "path": f"public/c1/sample-{MS}.webm"})
    assert plan_upload(kind="sample", account_id=ACC, content_type="audio/x-wav", size=100, now=NOW)["contentType"] == "audio/wav"
    with pytest.raises(ApiError, match="Type de fichier refusé"):
        plan_upload(kind="frame", account_id=ACC, project_id="v_abc", content_type="video/webm", size=100, t=0)


def test_bad_type_400_too_big_413_and_bad_fields():
    with pytest.raises(ApiError, match="Type de fichier refusé"):
        plan_upload(kind="audio", account_id=ACC, project_id="v_abc", content_type="application/x-msdownload", size=10)
    with pytest.raises(ApiError) as e:
        plan_upload(kind="frame", account_id=ACC, project_id="v_abc", content_type="image/jpeg", size=2 * 1024 * 1024, t=0)
    assert e.value.status == 413 and e.value.code == "FICHIER_TROP_GROS"
    with pytest.raises(ApiError, match="Instant"):
        plan_upload(kind="frame", account_id=ACC, project_id="v_abc", content_type="image/jpeg", size=10)
    with pytest.raises(ApiError, match="Personnage"):
        plan_upload(kind="dossier", account_id=ACC, project_id="v_abc", character_key="a b", content_type="application/pdf", size=10, sha256="a" * 64)
    with pytest.raises(ApiError, match="Projet"):
        plan_upload(kind="audio", account_id=ACC, project_id="../x", content_type="audio/ogg", size=10)


def test_a_path_sent_back_by_the_browser_stays_in_the_account_prefix():
    assert_own_path(f"{ACC}/v_abc/audio.ogg", f"{ACC}/v_abc")
    with pytest.raises(ApiError):
        assert_own_path("autre/v_abc/audio.ogg", f"{ACC}/v_abc")
    with pytest.raises(ApiError):
        assert_own_path(f"{ACC}/v_abc/../../x", f"{ACC}/v_abc")


def test_audio_frame_dossier_and_sample_go_to_the_right_paths(api, pg):
    r = api.post("/uploads", pg.nour, {"kind": "audio", "projectId": "le_dernier_car_extrait", "contentType": "audio/ogg", "size": 180_000})
    assert r.status_code == 200
    assert subset(r.json(), {"bucket": "media", "path": f"{pg.nour}/le_dernier_car_extrait/audio.ogg", "token": "t", "contentType": "audio/ogg"})
    r = api.post("/uploads", pg.nour, {"kind": "frame", "projectId": "le_dernier_car_extrait", "contentType": "image/jpeg", "size": 40_000, "t": 2500})
    assert r.json()["path"] == f"{pg.nour}/le_dernier_car_extrait/frames/2500.jpg"
    r = api.post("/uploads", pg.nour, {"kind": "dossier", "projectId": "p_hkeyet_jeddi", "characterKey": "jeddi", "contentType": "application/pdf", "size": 200_000, "sha256": "b" * 64})
    assert r.json()["bucket"] == "dossiers"
    r = api.post("/uploads", pg.nour, {"kind": "sample", "contentType": "audio/webm;codecs=opus", "size": 300_000})
    assert re.fullmatch(rf"{pg.nour}/sample-\d+\.webm", r.json()["path"])


def test_bad_type_too_big_other_account_unknown_character_extra_field_anonymous(api, pg):
    p = "le_dernier_car_extrait"
    assert api.post("/uploads", pg.nour, {"kind": "audio", "projectId": p, "contentType": "text/html", "size": 10}).status_code == 400
    assert api.post("/uploads", pg.nour, {"kind": "audio", "projectId": p, "contentType": "audio/ogg", "size": 30 * 1024 * 1024}).status_code == 413
    assert api.post("/uploads", pg.stranger, {"kind": "audio", "projectId": p, "contentType": "audio/ogg", "size": 100}).status_code == 403
    assert api.post("/uploads", pg.nour, {"kind": "dossier", "projectId": "p_hkeyet_jeddi", "characterKey": "personne", "contentType": "application/pdf", "size": 100, "sha256": "b" * 64}).status_code == 404
    assert api.post("/uploads", pg.nour, {"kind": "audio", "bucket": "samples", "projectId": p, "contentType": "audio/ogg", "size": 100}).status_code == 400
    assert api.post("/uploads", None, {"kind": "sample", "contentType": "audio/ogg", "size": 100}).status_code == 401


def test_public_upload_only_with_a_valid_pending_consent_token(api, pg):
    token = secrets.token_hex(32)
    cid = pg.val("insert into public.consents (project_id, character_key, email, token_hash) values ('p_hkeyet_jeddi', 'narr', 'x@y.tn', $1) returning id::text", sha256_hex(token))
    r = api.post("/public/uploads", None, {"token": token, "contentType": "audio/webm", "size": 50_000})
    assert r.status_code == 200
    assert re.fullmatch(rf"public/{cid}/sample-\d+\.webm", r.json()["path"])
    assert api.post("/public/uploads", None, {"token": secrets.token_hex(32), "contentType": "audio/webm", "size": 50}).status_code == 404
    pg.execute("update public.consents set status = 'autorisee' where id = $1::uuid", cid)
    assert api.post("/public/uploads", None, {"token": token, "contentType": "audio/webm", "size": 50}).status_code == 409
    assert api.post("/public/uploads", None, {"token": "court", "contentType": "audio/webm", "size": 50}).status_code == 400
