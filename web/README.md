# Sawti 360 · prototype web

Studio de doublage derja → français, bibliothèque de voix avec Passeport de voix, rémunération des titulaires en jetons, Passeport 360° signé et page de vérification publique.

## Pile technique

| Couche | Technologie | Dossier |
| --- | --- | --- |
| Interface | React 19, Vite, TypeScript | `src/` |
| Cœur partagé (règles, signatures, journal, fidélité) | TypeScript côté navigateur, port Python identique octet pour octet côté serveur | `src/core/`, `backend/sawti_api/core/` |
| API | **FastAPI** (Python 3.12), pydantic, asyncpg, httpx | `backend/sawti_api/` |
| Point d'entrée Vercel | une fonction Python, toutes les routes `/api/*` | `api/index.py` |
| Connexion, base, fichiers | Supabase Auth, Postgres, Storage | `../docs/backend/schema.sql` |
| IA | Groq (Whisper, LLM de repli), Gemini, Claude (relecture), ElevenLabs (voix) | `backend/sawti_api/ai/` |

Organisation de l'API :

```text
backend/sawti_api/
├─ main.py ........ application FastAPI : contrôle de connexion, limite de débit, erreurs JSON
├─ auth.py ........ contrôle de connexion : jeton Bearer exigé hors routes publiques
├─ supabase.py .... vérification des jetons (JWKS, ou /auth/v1/user pour l'ancien HS256),
│                   administration Auth et Storage (clé secrète, serveur seulement)
├─ db.py .......... pool asyncpg (Supabase, Session pooler)
├─ routes/ ........ 20 routeurs : projets, personnages, analyse, relecture, licences, paiements,
│                   autorisations, dossiers, génération, synthèse, passeports, journal, tâches…
├─ ai/ ............ prompts, schémas JSON, appels aux fournisseurs, règles déterministes
├─ core/ .......... port Python de src/core
└─ jobs.py ........ tâches longues : ligne `jobs` + seconde invocation signée sur Vercel
```

Documentation de référence : [ARCHITECTURE](../docs/backend/ARCHITECTURE.md), [API](../docs/backend/API.md), [IA](../docs/backend/IA.md), [installation](../docs/backend/SETUP.md).

## Ce qui est réel, ce qui est simulé

Avec `VITE_BACKEND=1` et les variables de [.env.example](.env.example) renseignées, le parcours est réel de bout en bout : connexion Supabase, analyse de la vidéo, traduction et relecture, autorisations par e-mail, licences et jetons, génération des voix, Passeport 360° signé par le serveur. Chaque étiquette `Simulé` ne passe à `Réel` que si le chemin réel s'est exécuté.

Sans back-end (`npm run dev:demo`), l'interface fonctionne seule avec des données fictives : moteur de règles, filtre de contenu, signatures Ed25519, journal à chaîne de hachage et vérificateur de fidélité restent réels dans le navigateur.

Les clés des fournisseurs ne quittent jamais le serveur. La route de synthèse refait toute la vérification (licence, usage, langue, validation humaine, filtre de contenu) avant d'appeler le moteur : appeler l'API directement ne contourne rien.

## Lancer en local

Prérequis : Node 20+ et Python 3.12+.

```bash
cd web
cp .env.example .env.local        # puis remplir les valeurs (docs/backend/SETUP.md § 5)
npm install
python -m venv backend/.venv
backend/.venv/Scripts/pip install -r backend/requirements-dev.txt   # macOS/Linux : backend/.venv/bin/pip
```

Puis deux terminaux :

```bash
npm run dev:api     # API FastAPI sur http://127.0.0.1:8000 (documentation en local : /api/docs)
npm run dev         # interface sur http://localhost:5173, /api relayé vers l'API
```

- `npm run dev:api:demo` : API avec audio de test silencieux, sans crédits ElevenLabs.
- `npm run seed` : données de démonstration dans la base Supabase.
- `npm run keys` : nouvelle paire de clés de signature des passeports.
- `npm run dev:demo` : interface seule, sans back-end.

## Tests

```bash
npm test            # cœur partagé et interface (Vitest)
npm run test:api    # API (pytest)
npm run typecheck
```

`npm run test:api` compte 165 tests. 81 tournent partout : règles, IA avec des fournisseurs simulés, connexion Supabase simulée au niveau HTTP. Les 84 autres demandent une base Postgres jetable (`TEST_DATABASE_URL`, voir [SETUP.md § 7](../docs/backend/SETUP.md)) : toutes les routes, sur le schéma réel et les données de `npm run seed`. Un test compare aussi, octet pour octet, le Passeport 360° construit et signé par l'API avec celui du code TypeScript du navigateur.

## Déployer sur Vercel

1. Importer le dépôt dans Vercel, avec `web` comme dossier racine (framework : Vite). Vercel construit l'interface et déploie `api/index.py` comme fonction Python (dépendances : `requirements.txt`).
2. Settings → Environment Variables : toutes les variables de `.env.example` (détail : [SETUP.md § 5](../docs/backend/SETUP.md)).
3. Sur une base créée avant FastAPI, exécuter la migration `docs/backend/migrations/2026-12-26_jobs_input.sql` dans l'éditeur SQL de Supabase.
4. Déployer, puis vérifier : `curl https://<adresse>/api/health`. La page `/verifier` est publique : c'est elle qu'ouvre le QR du Passeport 360°.
