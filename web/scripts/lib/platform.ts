/**
 * The few server pieces the Node seed scripts need, now that the API is Python (web/backend):
 * the platform signature (same Ed25519 key and payloads as web/backend/sawti_api/sign.py),
 * the head of the audit chain, and DEMO_EMAILS parsing.
 */
import * as ed from "@noble/ed25519";
import { sha512 } from "@noble/hashes/sha2.js";
import { bytesToHex, hexToBytes, utf8ToBytes } from "@noble/hashes/utils.js";
import type { Sql, TransactionSql } from "postgres";
import { GENESIS } from "../../src/core/audit";
import { DEMO_PUBLIC_KEY, licensePayload, signText } from "../../src/core/crypto";
import { passportPayload, type Passport360 } from "../../src/core/passport";
import type { VoiceLicense } from "../../src/core/types";

ed.hashes.sha512 = sha512;

const seedOf = (seed?: string) => {
  const s = (seed ?? process.env.SAWTI_SIGNING_SEED ?? "").trim().toLowerCase();
  return /^[0-9a-f]{64}$/.test(s) ? s : undefined;
};

/** Public key (hex) matching the seed; without one, the public demo key. */
export function publicKeyHex(seed?: string): string {
  const s = seedOf(seed);
  return s ? bytesToHex(ed.getPublicKey(hexToBytes(s))) : DEMO_PUBLIC_KEY;
}

function signTextServer(message: string): string {
  const s = seedOf();
  return s ? bytesToHex(ed.sign(utf8ToBytes(message), hexToBytes(s))) : signText(message);
}

export function signLicenseServer(lic: VoiceLicense): VoiceLicense {
  return { ...lic, signature: signTextServer(licensePayload(lic)) };
}

export function signPassportServer(p: Passport360): Passport360 {
  return { ...p, signature: { algorithme: "Ed25519", cle_publique: publicKeyHex(), valeur: signTextServer(passportPayload(p)) } };
}

export async function journalHead(sql: Sql | TransactionSql): Promise<{ count: number; head: string }> {
  const [row] = await (sql as Sql)<{ idx: number; entry_hash: string }[]>`select idx, entry_hash from public.audit_entries order by idx desc limit 1`;
  return row ? { count: row.idx + 1, head: row.entry_hash } : { count: 0, head: GENESIS };
}

export function parseDemoEmails(value: string | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  for (const pair of (value ?? "").split(",")) {
    const [key, email] = pair.split("=").map((x) => x?.trim());
    if (key && email && /^[a-z0-9_-]+$/i.test(key) && /^[^\s@]+@[^\s@]+$/.test(email)) out[key.toLowerCase()] = email.toLowerCase();
  }
  return out;
}
