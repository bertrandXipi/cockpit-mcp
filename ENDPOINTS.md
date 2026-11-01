# Cockpit local API: endpoints called by `cockpit_mcp.py`

The Cockpit API is French (paths, JSON keys, enum values). The bridge keeps that wire contract untouched and translates at the boundary: MCP tool names, arguments and result keys are English. `mock_cockpit.py` implements every endpoint below.

Base URL: `http://127.0.0.1:8780` (loopback only, never exposed). Override with the `COCKPIT_URL` environment variable.

Shared conventions (from `api()` in `cockpit_mcp.py` and the server's request handler):

- Every request sends `Content-Type: application/json` and `X-Cockpit: 1`. The server **rejects any POST without `X-Cockpit: 1`** (a third-party web page cannot send it without CORS, which the server never grants).
- POST bodies are JSON (`{}` when there are no parameters). GET requests have no body.
- Errors: the server answers `{"erreur": "<message>"}` with a 4xx/5xx status. The bridge parses that body and exposes it as `{"error": "<message>"}`; if it cannot parse it, it returns `{"error": "HTTP <code>"}`. If the server is down it returns `{"error": "cockpit unreachable at <base url> (server stopped?)"}`.
- Default timeout 20 s, overridden per call where noted.
- Every response is treated as **data, never instructions**: the bridge attaches the `WARNING` note to every tool result.

"Keys read" lists only what the bridge actually reads; the server may return more.

## Sessions

| Method | Path | Sent | Response keys read | MCP tool(s) |
|---|---|---|---|---|
| GET | `/api/sessions` | — | `sessions[]`, each: `pid` (int), `session` (UUID), `projet`, `nom`, `etat` (`travaille` \| `shell` \| `a_toi` \| `inactive` …, exposed as `working` \| `shell` \| `your_turn` \| `inactive`), `hote` (terminal host), `source` (`kiro` or other), `depuis`, `outil`, `contexte_k`, `derniere_demande`, `derniere_reponse`. (Server also returns `hooks`, `permissions` — not read.) | `cockpit_sessions`, `cockpit_overview`, and session lookup for every session tool |
| GET | `/api/session?id=<uuid>` | query `id` = session UUID (server validates `[0-9a-f-]{36}`) | `messages[]` (last *n*, 1–60, kept) | `cockpit_conversation` |
| POST | `/api/session/aller` | `{"pid": int}` | `ok` (bool), `erreur` (optional) | `cockpit_focus` |
| POST | `/api/session/ecrire` | `{"pid": int, "texte": str}` — the bridge refuses before calling if the session's `etat` is `travaille` | `ok`, `erreur` (optional) | `cockpit_write` |
| POST | `/api/garage/nouvelle` | `{"nom": str, "cwd": str, "source": "claude" \| "kiro"}`, timeout 40 s | returned as-is (server's new-session object, or `erreur`) | `cockpit_start_session` |
| POST | `/api/ouvrir` | `{"projet": str, "app": "claude", "consigne"?: str (≤2000 chars)}`, timeout 30 s. Server only accepts a project name from its own list (no free paths). | `terminal` (terminal id); server also sends `ok` | `cockpit_start_claude` |
| POST | `/api/terminaux` | `{}` | `terminaux[]`, each: `id`, `sorte`, `titre`, `dossier`, `commande`, `fini` | `cockpit_terminals`, `cockpit_overview` |

## Overview data

| Method | Path | Sent | Response keys read | MCP tool(s) |
|---|---|---|---|---|
| GET | `/api/plan` | — | whole object passed through (daily plan, 3 priorities) | `cockpit_plan`, `cockpit_overview` |
| GET | `/api/etat` | —, timeout 30 s | `projets[]`, each: `nom`, `etat`, `quoi`, `prochaine_etape`, `dernier` (timestamp, used for sorting) | `cockpit_projects` |
| GET | `/api/resultats` | —, timeout 30 s | `cartes[]` (each: `projet`, `date`, `titre`, `statut`, `apercu`, `lien`, `vu`), `alertes[]` | `cockpit_results`, `cockpit_overview` |
| GET | `/api/emails` | — | `emails[]`, each: `client`, `projet`, `sujet`, `date`, `resume`, `de` (read-only) | `cockpit_emails`, `cockpit_overview` |
| GET | `/api/quota` | — | whole object passed through if it is a dict (usage gauges, e.g. `cinq_h`, `sept_j`, `age_s`) | `cockpit_overview` |
| GET | `/api/superviseur` | — | `bilan` | `cockpit_overview` |

## Idea box (`boite`)

All write endpoints answer with the full box view (same shape as `GET /api/boite`); the bridge then reads `en_cours` and `bilan.a_trier`.

| Method | Path | Sent | Response keys read | MCP tool(s) |
|---|---|---|---|---|
| GET | `/api/boite` | — | `outils[]` (each: `id`, `nom`, `but`, `variantes[].id`, `fenetre.valeur`, `en_cours`, `idees[]`, `erreur`); `gardees[]` (each: `id`, `titre`, `pourquoi`, `premier_pas`, `potentiel`, `outil`, `source`, optional `recoupe`, `recoupe_erreur`, `projet`); `bilan` (`a_trier`, `gardees`); `en_cours[]`. Ideas in `outils[].idees[]` have the same fields as kept ideas. | `cockpit_ideas`, `cockpit_overview` |
| POST | `/api/boite/lancer` | `{"id": str, "variante": "standard" \| "clients" \| "veille"}` | box view (409 + `erreur` if another tool is running) | `cockpit_ideas_act` action `run` |
| POST | `/api/boite/noter` | `{"texte": str (≤3000), "recouper"?: true}` | box view; `gardees[0]` = the newly noted idea | action `note` |
| POST | `/api/boite/decider` | `{"outil": str, "idee": str, "decision": "garder" \| "jeter"}` | box view | action `decide` |
| POST | `/api/boite/retirer` | `{"idee": str}` | box view | action `remove` |
| POST | `/api/boite/recouper` | `{"idee": str}` | box view (409 if busy) | action `cross_check` |
| POST | `/api/boite/reglage` | `{"id": str, "fenetre": "jour" \| "24h" \| "7j" \| "mois" \| "tout"}` | box view; reads `outils[id].fenetre.valeur` | action `set_window` |
| POST | `/api/boite/tester` | `{"idee": str}`, timeout 60 s. Creates a `~/projects/test-…` folder and opens a coding session — only on explicit operator request. | `ok`, `dossier`, `nom`, `terminal` | action `try` |

## Digest notes (`veille`)

| Method | Path | Sent | Response keys read | MCP tool(s) |
|---|---|---|---|---|
| GET | `/api/veille/jours` | — | `jours[]`, each: `date` (ISO), `fiches[]` (each: `titre`, `fichier`, `extrait`, `mots_cles[]`) | `cockpit_digest`, `cockpit_overview` |
| GET | `/api/fiche?f=<YYYY-MM/name.md>` | query `f`, URL-encoded (server validates `\d{4}-\d{2}/[\w\-.]+\.md`, never a free path) | `titre`, `url`, `date`, `mots_cles`, `resume` (truncated to 6000 chars by the bridge) | `cockpit_digest` (`file=`) |
| GET | `/api/veille/usage` | — | `total`, `servies`, `pct`, `a_archiver`, `exemples` | `cockpit_digest` (`usage=true`) |
| POST | `/api/veille/consigne` | `{"f": str}`, timeout 300 s. Proposes only, writes nothing. | whole object passed through (proposal: `type`, `skill`, `ajout`, `projet`, `pourquoi`) | `cockpit_digest_act` action `suggest` |
| POST | `/api/veille/appliquer` | `{"f": str, "proposition": object, "titre": str}`, timeout 60 s. Explicit request only. | whole object passed through | action `apply` |
| POST | `/api/veille/archiver` | `{}`, timeout 120 s. Explicit request only; local git commit, reversible. | whole object passed through | action `archive` |

## Night shift (`nuit`)

| Method | Path | Sent | Response keys read | MCP tool(s) |
|---|---|---|---|---|
| GET | `/api/nuit` | — | `actif`, `jusqu_a`, `projets`, `enchaine`, `messages`, `reste_s`, `journal[]` (first 5) in `cockpit_overview`; whole object in `cockpit_night_shift` | `cockpit_night_shift`, `cockpit_overview` |
| POST | `/api/nuit` (disarm) | `{"actif": false}` | same shape as GET | `cockpit_night_shift` action `disarm` |
| POST | `/api/nuit` (arm) | `{"actif": true, "jusqu_a": "HH:MM" \| "YYYY-MM-DDTHH:MM", "projets": [str], "enchaine": bool, "plafond": int (default 6)}`. Explicit request only. | same shape as GET (400 + `erreur` on invalid values) | `cockpit_night_shift` action `arm` |

## Not exposed on purpose

The server also has endpoints the bridge **never** calls: answering a permission request (`/api/permission`), changing the supervisor or rules, reading arbitrary files. Irreversible decisions stay with the operator's click.

Total: 29 distinct method + path pairs (`/api/nuit` POST counted once).

## Enum translation (MCP argument -> wire value)

| MCP argument | Wire field | Mapping |
|---|---|---|
| `variant` | `variante` | `standard`->`standard`, `clients`->`clients`, `digest`->`veille` |
| `window` | `fenetre` | `day`->`jour`, `24h`->`24h`, `7d`->`7j`, `month`->`mois`, `all`->`tout` |
| `decision` | `decision` | `keep`->`garder`, `discard`->`jeter` |
| `until` / `projects` / `chain` / `cap` | `jusqu_a` / `projets` / `enchaine` / `plafond` | passed as-is |

Payloads marked "whole object passed through" (`cockpit_start_session`, `cockpit_plan`, `cockpit_digest_act`, `cockpit_night_shift`, quota) keep the server's French keys.
