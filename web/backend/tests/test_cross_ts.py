"""
Byte-for-byte agreement with the TypeScript core (web/scripts/test-vectors.ts): a passport built and
signed by the API must be the one the browser builds and verifies. Needs Node and web/node_modules
(npm install); skipped otherwise.
"""

from __future__ import annotations

import json

import pytest

from sawti_api.core.canonical import parse_iso
from sawti_api.core.crypto import verify_text
from sawti_api.core.passport import passport_payload
from sawti_api.core.passport_build import draft_passport
from sawti_api.env import set_env_for_tests
from sawti_api.sign import public_key_hex, sign_passport_server

from helpers import NODE, TSX, vectors

pytestmark = pytest.mark.skipif(not NODE or not TSX.exists(), reason="Node ou web/node_modules absent (npm install)")


def project_ids() -> list[str]:
    if not NODE or not TSX.exists():
        return []
    return list(vectors()["projects"])


def test_vectors_cover_the_demo_projects():
    assert len(project_ids()) >= 3


def test_public_key_matches():
    v = vectors()
    assert public_key_hex(v["seed"], use_env=False) == v["publicKey"]


@pytest.mark.parametrize("pid", project_ids())
def test_draft_passport_matches_typescript(pid: str):
    v = vectors()
    case = v["projects"][pid]
    draft = draft_passport(v["data"], case["project"], parse_iso(v["when"]))
    assert json.loads(json.dumps(draft)) == case["draft"]
    assert passport_payload(draft) == case["payload"]


@pytest.mark.parametrize("pid", project_ids())
def test_passport_signature_matches_typescript(pid: str):
    v = vectors()
    case = v["projects"][pid]
    set_env_for_tests({"SAWTI_SIGNING_SEED": v["seed"]})
    signed = sign_passport_server(case["draft"])
    assert signed["signature"] == case["signed"]["signature"]
    # The TypeScript-signed passport verifies with the Python core, and any change breaks it.
    sig = case["signed"]["signature"]
    assert verify_text(passport_payload(case["signed"]), sig["valeur"], sig["cle_publique"])
    tampered = {**case["signed"], "identite": {**case["signed"]["identite"], "titre": "Autre film"}}
    assert not verify_text(passport_payload(tampered), sig["valeur"], sig["cle_publique"])
