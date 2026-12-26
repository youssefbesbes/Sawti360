/**
 * Tests only: writes the demo data (scripts/lib/seed-db.ts, the code behind `npm run seed`) into a
 * throwaway test database, for the Python API's integration tests (web/backend/tests/conftest.py).
 *
 *   DATABASE_URL=… NOUR_ID=<uuid> LINA_ID=<uuid> node node_modules/tsx/dist/cli.mjs scripts/test-seed.ts
 *
 * The auth users must already exist (the tests insert them into their stand-in auth.users table).
 * Prints the SeedSummary as JSON.
 */
import postgres from "postgres";
import { seedDatabase } from "./lib/seed-db";

const url = process.env.DATABASE_URL;
const nour = process.env.NOUR_ID;
const lina = process.env.LINA_ID;
if (!url || !nour || !lina) {
  console.error("DATABASE_URL, NOUR_ID et LINA_ID sont requis.");
  process.exit(1);
}

const sql = postgres(url, { prepare: false, max: 1, onnotice: () => {} });
try {
  const summary = await seedDatabase(sql, { nour, lina });
  process.stdout.write(JSON.stringify(summary));
} catch (err) {
  console.error(err instanceof Error ? err.message : err);
  process.exitCode = 1;
} finally {
  await sql.end({ timeout: 1 });
}
