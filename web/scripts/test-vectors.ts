/**
 * Reference values computed by the TypeScript core, compared byte for byte by the Python API's tests
 * (web/backend/tests/test_cross_ts.py). Prints one JSON document on stdout; writes nothing.
 *
 *   node node_modules/tsx/dist/cli.mjs scripts/test-vectors.ts
 *
 * For every project of the simulated demo: the inputs of draftPassport(), the passport it builds at
 * a fixed date, its canonical payload, and the same passport signed by the server key derived from a
 * fixed test seed (never a real key). Also the audit entry the browser would append after the demo journal.
 */
import { appendEntry } from "../src/core/audit";
import { passportPayload } from "../src/core/passport";
import { draftPassport } from "../src/state/passportBuild";
import { seed } from "../src/state/seed";
import { publicKeyHex, signPassportServer } from "./lib/platform";

export const TEST_SEED = "11".repeat(32);
process.env.SAWTI_SIGNING_SEED = TEST_SEED;

const when = new Date("2026-12-26T10:00:00.000Z");
const s = seed();
const data = { validator: s.validator, usage: s.usage, licenses: s.licenses, journal: s.journal, requests: s.requests };

const projects: Record<string, unknown> = {};
for (const pid of s.order) {
  const project = s.projects[pid];
  const draft = draftPassport(data, project, when);
  projects[pid] = { project, draft, payload: passportPayload(draft), signed: signPassportServer(draft) };
}

const auditAt = new Date("2026-11-20T10:00:00.000Z");
const audit = appendEntry(s.journal, "Nour Films", "TEXTE_VALIDE", { segment: "s1" }, "VALIDE", auditAt).at(-1);

process.stdout.write(JSON.stringify({ seed: TEST_SEED, publicKey: publicKeyHex(TEST_SEED), when: when.toISOString(), data, projects, audit: { at: auditAt.toISOString(), entry: audit } }));
