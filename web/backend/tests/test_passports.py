"""A8 · signatures and passports (port of web/server/passports.test.ts). Tests run in order."""

from __future__ import annotations

import pytest

from conftest import TEST_SEED
from helpers import subset, verify_in_browser
from sawti_api.ai import elevenlabs
from sawti_api.ai.elevenlabs import Speech
from sawti_api.core.catalog import PROJECT
from sawti_api.core.crypto import DEMO_PUBLIC_KEY, platform_public_key, sign_text, license_payload, verify_license
from sawti_api.core.workflow import passport_id
from sawti_api.sign import public_key_hex, sign_license_server

PID = PROJECT["id"]
KEY = public_key_hex(TEST_SEED, use_env=False)


@pytest.fixture(autouse=True, scope="module")
def synthesizer():
    async def fake(_voice: str, text: str, **_kw) -> Speech:
        return Speech(bytes=text.encode("utf-8"), mime="audio/mpeg", mock=False, ms=5)

    elevenlabs.set_synthesizer_for_tests(fake)
    yield
    elevenlabs.set_synthesizer_for_tests(None)


def test_server_verifies_with_its_seed_key_and_seeded_licences_are_signed_with_it(api, pg):
    assert KEY != DEMO_PUBLIC_KEY
    assert platform_public_key() == KEY
    assert api.get("/health").json()["publicKey"] == KEY
    rows = [r["data"] for r in pg.rows("select data from public.voice_licenses")]
    assert len(rows) > 5
    assert all(verify_license(d) for d in rows)
    # A licence signed with the public demo key is not trusted by a server that has its own seed.
    assert not verify_license({**rows[0], "signature": sign_text(license_payload(rows[0]))})
    assert verify_license(sign_license_server(rows[0]))


def test_gate_accepts_server_signed_licences_refuses_an_altered_one(api, pg):
    assert api.patch(f"/projects/{PID}/segments/s2", pg.nour, {"validated": True}).status_code == 200
    ok = api.post(f"/projects/{PID}/segments/s2/synthesize", pg.nour).json()
    assert subset(ok["gen"], {"status": "ok", "decision": {"reason_code": "OK", "license_id": "VL-2026-0002"}})
    # Someone widens Sami's licence in the base without the platform's key.
    pg.execute("""update public.voice_licenses set data = jsonb_set(data, '{allowed_uses}', '["doublage_film","publicite"]') where license_id = 'VL-2026-0002'""")
    refused = api.post(f"/projects/{PID}/segments/s2/synthesize", pg.nour).json()
    assert subset(refused["gen"], {"status": "refused", "decision": {"reason_code": "SIGNATURE_INVALIDE"}})
    pg.execute("""update public.voice_licenses set data = jsonb_set(data, '{allowed_uses}', '["doublage_film","bande_annonce"]') where license_id = 'VL-2026-0002'""")
    assert api.post(f"/projects/{PID}/segments/s2/synthesize", pg.nour).json()["gen"]["status"] == "ok"


def test_passport_signed_after_generation_read_without_account_verified_in_browser(api, pg):
    for s in ("s1", "s2", "s3", "s4", "s5", "s6"):
        api.patch(f"/projects/{PID}/segments/{s}", pg.nour, {"validated": True})
    assert api.post(f"/projects/{PID}/generation", pg.nour).status_code == 202
    pid = passport_id(PID)
    r = api.get(f"/public/passports/{pid.lower()}")
    assert r.status_code == 200
    passport, journal = r.json()["passport"], r.json()["journal"]
    assert passport["identifiant"] == pid
    assert subset(passport["signature"], {"algorithme": "Ed25519", "cle_publique": KEY})
    assert passport["transparence"]["repliques_generees"] == 6
    assert passport["responsabilite"]["validateur"] == "Nour Films"
    assert len(journal) == passport["responsabilite"]["nombre_entrees"]
    check = verify_in_browser(passport, journal, KEY)
    assert check["checks"] == {"signature": "ok", "cle": "ok", "journal": "ok"}
    assert check["valid"]
    # One field changed → signature invalid; a journal entry changed → chain broken.
    forged = {**passport, "transparence": {**passport["transparence"], "repliques_generees": 7}}
    assert verify_in_browser(forged, journal, KEY)["checks"]["signature"] == "fail"
    tampered = [({**e, "actor": "Quelqu’un d’autre"} if i == 3 else e) for i, e in enumerate(journal)]
    assert verify_in_browser(passport, tampered, KEY)["checks"]["journal"] == "fail"
    # A browser trusting only the demo key (simulated mode) does not vouch for the server's passport.
    assert verify_in_browser(passport, journal, DEMO_PUBLIC_KEY)["checks"]["cle"] == "fail"
    boot = api.get("/bootstrap", pg.nour).json()
    assert boot["passports"][PID]["signature"]["valeur"] == passport["signature"]["valeur"]


def test_export_passport_signs_again_and_journals_it_other_account_refused(api, pg):
    before = api.get(f"/public/passports/{passport_id(PID)}").json()["passport"]
    r = api.post(f"/projects/{PID}/passport", pg.nour)
    assert r.status_code == 200
    again = r.json()
    assert again["signature"]["valeur"] != before["signature"]["valeur"]
    assert again["responsabilite"]["nombre_entrees"] > before["responsabilite"]["nombre_entrees"]
    last = pg.row("select action, decision from public.audit_entries order by idx desc limit 1")
    assert last == {"action": "PASSEPORT_EXPORTE", "decision": "SIGNE"}
    read = api.get(f"/public/passports/{passport_id(PID)}").json()
    assert read["passport"]["signature"]["valeur"] == again["signature"]["valeur"]
    assert verify_in_browser(read["passport"], read["journal"], KEY)["valid"]
    assert api.post(f"/projects/{PID}/passport", pg.stranger).status_code == 403
    assert api.post(f"/projects/{PID}/passport").status_code == 401


def test_example_passport_bledi_is_server_signed_and_verifiable(api, pg):
    read = api.get(f"/public/passports/{passport_id('p_bledi_5')}").json()
    assert read["passport"]["identite"]["titre"] == "Bledi, épisode 5"
    assert verify_in_browser(read["passport"], read["journal"], KEY)["valid"]


def test_unknown_or_malformed_id_is_not_found(api):
    assert api.get("/public/passports/S360-ZZZZ-ZZZZ").status_code == 404
    assert api.get("/public/passports/n'importe-quoi").status_code == 404
