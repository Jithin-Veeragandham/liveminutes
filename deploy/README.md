# Deployment (Google Cloud)

LiveMinutes runs on Google Cloud as a **main VM** plus **autoscaled bot servers**:
- **The main VM** runs the same Docker stack as a laptop (Attendee's API and scheduler, Redis, our bridge), with
  Caddy for HTTPS and oauth2-proxy for Google sign-in in front.
- **Attendee's database** is Cloud SQL.
- **Meeting bots** (one Chrome browser each) run on bot servers that are added and removed with the number of
  meetings.

Everything is in this folder, and the cloud resources are Terraform. Nothing deploys automatically: a person always
starts a deploy, from a computer or from GitHub.

| | |
|---|---|
| **Site** | `https://liveminutes.duckdns.org` (`terraform output url`; without `domain` set, `https://<ip>.sslip.io`) |
| **Organizer pages** (`/live`, Send bot, Share, Stop LiveMinutes) | Google sign-in, only for the accounts in `allowed_emails` |
| **Participant pages** (`/m/<meeting>`) | Public; protected by each meeting's access code, as on a laptop. The bot posts only this link in the meeting chat: a signed-in organizer who opens it goes on to their own view (`/live/<meeting>`) |
| **Cost** | ~$68/month base from the free-trial credit, since the nightly sleep is off for now (~$44 with it on: main VM ~$28 for 14 h a day, Cloud SQL ~$10, disks ~$2, IP ~$3.6, registry ~$0.5), plus ~$0.07/hour per bot server while one runs (only when 2+ meetings run at once). The budget alert's `monthly_budget_usd` is 40 (the default), below the always-on base |
| **Capacity** | 1 meeting on the main VM, plus 2 per bot server, up to 3 bot servers: 7 meetings at once (`max_launchers`, `bots_per_launcher`) |

## Contents

```
deploy/
  README.md            this file
  HANDOFF.md           one-time GitHub setup for the repo owner (variables, environments, approvers)
  terraform/           every cloud resource (Infrastructure as Code)
    main.tf              APIs, static IP, firewall, main VM, data disk
    scale.tf             Cloud SQL, Artifact Registry, bot servers (instance group + template)
    secrets.tf           Secret Manager (API keys, OAuth client, generated secrets, allowed emails)
    github.tf            Workload Identity Federation: GitHub Actions deploy without any key
    schedule.tf          the nightly sleep (on by default; the deployed site sets schedule_enabled = false for now)
    monitoring.tf        uptime check, alerts (down, memory, notes fell back to the baseline), notes-error metric,
                         budget
    variables.tf, outputs.tf, terraform.tfvars.example
  vm/                  what runs on the VM
    startup.sh           every boot: data disk, Docker (logs to Cloud Logging), Ops Agent, watchdog, start the app
    up.sh                one deploy: install code, .env from Secret Manager, first-time Attendee setup, build, start,
                         the daily drift check (liveminutes-drift service + timer)
    shutdown.sh          when the VM stops: remove the bot servers, turn the "is down" alert off
    watchdog.sh          every minute: restart the stack if /health fails 3 times in a row
    scaler.py            the bot-server autoscaler (a service on the main VM)
    launcher.sh          a bot server's boot script: Attendee image, settings, bot launcher, heartbeat
    attendee_settings.py Attendee's settings for Cloud SQL
    compose.gcp.yaml     cloud additions to the laptop compose files: Caddy, oauth2-proxy, Cloud SQL, Redis,
                         this VM's bot launcher, restart policies
    oauth2-proxy/        the sign-in and sign-in error pages
    pages/               the signed-out page
    Caddyfile            HTTPS + who can reach what
  gate/                the deploy gate
    gate.py, gate.json   checks the logged test metrics before a deploy (below)
  scripts/             run from a computer; the GitHub Actions run the same scripts
    setup.sh             create or update the cloud resources (terraform apply)
    knowledge_db.sh      the knowledge base's database on Cloud SQL, once (gcloud)
    set_secret.sh        store an API key or the OAuth client in Secret Manager
    deploy.sh            gate, upload, start
    notes_engine.sh      switch the live notes between Gemini and the baselines (rollback)
    status.sh            what runs: commit, engine, health, containers, memory, last deploys
    vm.sh                stop / start the VM
    wake.sh              start the VM and wait until the site answers
    common.sh            shared by the scripts (project, zone, SSH to the VM)
    ci_install.sh        test dependencies for GitHub Actions
  tests/               the autoscaler's decisions (pytest)
monitoring/drift_cusum.py  the drift check the VM runs daily (MONITORING.md)
.github/workflows/
  deploy.yml           Deploy (manual)
  notes-engine.yml     Notes engine (manual)
  ops.yml              Ops: status, wake, stop, start (manual)
  checks.yml           tests + gate on every push and pull request (deploys nothing)
```

## How it works

```
 Internet ──HTTPS──▶ Caddy (:443, Let's Encrypt)
                       ├─ /m/*, /static/*  ──────────────────────────▶ bridge :8776   (participants)
                       ├─ /oauth2/*        ──▶ oauth2-proxy (Google sign-in)
                       └─ everything else  ──▶ oauth2-proxy: signed in and allowed?
                                                 yes ─▶ bridge :8776 + X-LM-Organizer-Secret  (organizer)
                                                 no  ─▶ Google sign-in page
 ┌───────────── main VM (e2-standard-2) ───────────┐        ┌──── bot servers (0-3, autoscaled) ────┐
 │ bridge ◀── wss audio / webhooks ──────────────┼────────┤ launcher → bot containers (Chrome)   │
 │ Attendee app, scheduler, worker               │        │ 2 meetings each (e2-standard-2)      │
 │ Redis (queue) ◀───────────────────────────────┼────────┤                                      │
 │ launcher → 1 bot container                    │        └───────────────────────────────────────┘
 │ scaler.py: adds / removes bot servers         │
 └──────────────┬────────────────────────────────┘
                ▼
   Cloud SQL (Attendee's database, daily backups)        Artifact Registry (bot image)
 bridge ──▶ Groq (speech to text), Gemini (live notes; free or paid key per meeting)
```

- **Bot warm-up:** after each deploy or boot (main VM, `vm/up.sh`) and when a bot server starts (`vm/launcher.sh`),
  Chrome and the bots' code are loaded once, so the first meeting doesn't wait on the disk (Chrome: ~28 s cold, ~2 s warm).
- **Main VM** (`e2-standard-2`: 2 vCPUs, 8 GB; e2-medium was too slow for Teams in Chrome), Debian 12, in `us-central1-a`.
- **Nightly sleep** ([`terraform/schedule.tf`](terraform/schedule.tf)). **On by default** (`schedule_enabled` defaults to
  `true` in `variables.tf`, and `terraform.tfvars.example` doesn't set it). **The deployed site has it off for now**: its
  `terraform.tfvars` sets `schedule_enabled = false`; remove that line and `terraform apply` to turn it on. When on, the VM stops at midnight and starts at 10 am
  US Eastern (`sleep_cron`, `wake_cron`, `schedule_enabled` in `variables.tf`). On the way down,
  [`vm/shutdown.sh`](vm/shutdown.sh) removes the bot servers and turns the "is down" alert off (startup turns it back
  on). Wake it outside those hours: `deploy/scripts/wake.sh` (waits until the site answers), or Actions → Ops → wake.
  It then stays up until the next midnight; `deploy/scripts/vm.sh stop` puts it back to sleep.
  - **Memory:** one meeting bot (~2 GB) plus the rest of the stack (~1 GB). A 2 GB swap file absorbs peaks.
- **Where the data lives**, all kept when a VM is rebuilt:
  - **Cloud SQL** (`liveminutes-db`, Postgres 15, private IP only): Attendee's database (bots, accounts, API
    key). Daily backups, kept 7 days.
    It also holds the **knowledge base** (Feature 3): database `knowledge`, user `knowledge` (password in Secret
    Manager, `liveminutes-knowledge-db-password`), with the pgvector extension. Made once with
    `deploy/scripts/knowledge_db.sh` (gcloud, outside Terraform). The bridge creates its tables on first start and
    keeps only approved minutes there; `up.sh` passes `LIVEMINUTES_DB_URL`. Until it exists, the bridge keeps the
    knowledge base in memory.
  - **Data disk** (`liveminutes-data`, 30 GB, at `/mnt/data`): the transcripts and meeting folders, Redis, the
    certificates and the app. It survives a VM rebuild, and Terraform refuses to delete it. There are no disk
    snapshots and no transcript backup, by choice (cost). For a one-off copy: Console → **Compute Engine → Disks →
    liveminutes-data → Create snapshot**.
- **Bot servers** (`liveminutes-launchers` instance group, Container-Optimized OS, `e2-standard-2`) hold nothing:
  they can be removed at any time when idle. Each pulls the bot image from Artifact Registry, its settings from
  Secret Manager, and runs Attendee's launcher. Each meeting's bot runs in its own container.
- **Only ports 80 and 443 are open.** SSH goes through IAP (`gcloud compute ssh --tunnel-through-iap`) and needs
  a Google account with access to the project. Attendee's own pages never leave the VM.
- **Organizer pages:** the bridge serves them only to requests that carry `X-LM-Organizer-Secret`.
  - Caddy adds that header only after oauth2-proxy confirms the sign-in, and strips it from all other traffic.
  - On a laptop the secret is empty, so nothing changes there (`1_ingestion/ui/access.py`).
- **Secrets** live in Secret Manager. `up.sh` writes them into the VM's `.env` on each deploy.
  - **API keys and the OAuth client** are added with `set_secret.sh`, so they never enter Terraform's state.
  - **Generated secrets** (cookie, organizer header) are made by Terraform.
- **Code delivery:** the code reaches the main VM as `git archive <commit>`, which contains only committed files,
  never `.env` or local transcripts. Images are built on the main VM; the bot image is pushed to Artifact Registry
  for the bot servers, only when it changed.

## First deploy (once)

Needs `gcloud` (logged in as a project owner: `gcloud auth login --update-adc`) and `terraform` on your computer.

1. **Settings:** `cp deploy/terraform/terraform.tfvars.example deploy/terraform/terraform.tfvars`, then set:
   - `project_id`
   - `allowed_emails`: who may sign in
   - `alert_email`
   - `billing_account`: from `gcloud billing accounts list`

   This file is gitignored because it holds people's emails.
2. **Cloud resources:** `bash deploy/scripts/setup.sh`.
   - It creates the Terraform state bucket (`<project>-liveminutes-tfstate`), then runs `terraform apply`.
   - It prints the site URL, the OAuth redirect URI and the GitHub variables.
3. **API keys:** run `bash deploy/scripts/set_secret.sh <name>` once for each of `groq-api-key`, `gemini-api-key`
   (free) and `gemini-api-key-paid`. Each asks for the value without showing it.
4. **Google sign-in client:** in the Google Cloud console, under **Google Auth Platform**:
   - **Get started:** app name `LiveMinutes`, audience **External**.
   - **Audience → Test users:** add the allowed emails.
   - **Clients → Create client:** type **Web application**, redirect URI = the printed `oauth_redirect_uri`.
   - **Store it:** run `set_secret.sh oauth-client-id` and `set_secret.sh oauth-client-secret`.
5. **Deploy:** `bash deploy/scripts/deploy.sh`.
   - The first time, it also clones and builds Attendee (10–20 min), creates its database and an account, and makes
     the bridge's Attendee API key.
6. **GitHub buttons:** see `HANDOFF.md` (repo owner, once).

## Day to day

From a computer (in the repo, with `gcloud` logged in) or from GitHub (**Actions** tab → workflow → **Run
workflow**). Both run the same scripts.

| Task | Computer | GitHub |
|---|---|---|
| Deploy the current commit (Gemini notes) | `deploy/scripts/deploy.sh` | **Deploy** |
| Deploy with the baseline notes | `deploy/scripts/deploy.sh --engine baseline` | **Deploy**, `engine: baseline` |
| Roll the code back to an older commit | `deploy/scripts/deploy.sh --ref <commit>` | **Deploy**, `ref: <commit>` |
| Deploy although the gate fails | `deploy/scripts/deploy.sh --override "<reason>"` | **Deploy**, `override_reason`, then a reviewer approves |
| Switch live notes to the baselines, no restart (emails the alert address) | `deploy/scripts/notes_engine.sh baseline ["<reason>"]` | **Notes engine**, `baseline` |
| Switch live notes back to Gemini | `deploy/scripts/notes_engine.sh llm` | **Notes engine**, `llm` |
| See what runs | `deploy/scripts/status.sh` | **Ops**, `status` |
| Start the VM and wait until the site answers | `deploy/scripts/wake.sh` | **Ops**, `wake` |
| Stop / start the VM (save credit) | `deploy/scripts/vm.sh stop` / `start` | **Ops**, `stop` / `start` |
| Change an API key | `deploy/scripts/set_secret.sh <name>`, then deploy | — |
| Add or remove someone who may sign in | edit `allowed_emails` in `terraform.tfvars`, `setup.sh`, then deploy | — |
| Change machine size, alerts, budget | edit `deploy/terraform/*.tf` or `terraform.tfvars`, then `setup.sh` | — |
| Create the knowledge base's database (once) | `deploy/scripts/knowledge_db.sh`, then deploy | — |

**Meeting page features in the cloud:**
- **Send bot:** the dialog has a **Gemini key** choice: **Paid** (the default here) or **Free** (~500 updates a
  day). That meeting's notes use the key picked.
  It also has **Live notes update every**: **30 seconds** (the default) or **120 seconds** (recommended: what the
  test evals measured, and a quarter of the Gemini calls).
- **Pause / Resume:** the header button (or the banner, or ⌘K) stops recording; the bot posts "Paused by …" in the
  chat, and nothing is recorded or transcribed until someone resumes.
- **Stop LiveMinutes:** on a running meeting's header, the organizer's **Stop LiveMinutes** button makes the bot leave. The meeting then
  ends as usual: last notes update, everything kept.

## Rollback

There are two independent ways back.

1. **Notes engine (fast, no restart):** `notes_engine.sh baseline` (or the **Notes engine** workflow) makes every
   meeting's live notes come from the deterministic baselines from its next update, meetings in progress
   included:
   - **Summary:** tuned TextRank over the meeting so far.
   - **Action items:** the phrase rules, as the Week 7 card's fallback says. Every item shows the lines the rules
     found it in (its source chips) and **Owner unclear** (the rules' guess is shown as a hint only).
     Participants assign each owner at review with the normal Edit, and the edit log records it.
   - **Demo meetings** show these baseline notes too, instead of their script, so a Demo shows the rollback.

   It needs no API key and no quota, and gives the same output for the same transcript. `notes_engine.sh llm`
   switches back, and Demo meetings show their script again. The choice survives restarts
   (`sessions/.notes_engine`).

   **A switch replaces a running meeting's notes (known limitation).** The baseline rebuilds them from the whole
   transcript, so at its first update the LLM's summary and action items are replaced by the baseline's. Back on
   `llm`, Gemini continues from the notes as they are then, the baseline's (it reads the rules' guesses as the
   owners), so the LLM's earlier action items don't come back. Items a person already edited, approved or deleted
   are kept: the edit log freezes them (`1_ingestion/ui/editlog.py`).

   Test-set scores of what you switch to (from the deploy gate):

   | | Gemini (live, 120 s) | Baselines |
   |---|---|---|
   | Summary ROUGE-1 / BERTScore, AMI | 0.416 / 0.863 | 0.321 / 0.820 |
   | Summary ROUGE-1 / BERTScore, synthetic | 0.497 / 0.876 | 0.419 / 0.840 |
   | Action items F1, AMI / synthetic | 0.26 / 0.86 | 0.10 / 0.70 |

2. **Code:** `deploy.sh --ref <older commit>` redeploys any earlier commit. `status.sh` and the deploy log show
   what ran when.

**Automatic fallback:** a daily drift check on the VM (`liveminutes-drift.timer`, 11:00 UTC, installed by
`vm/up.sh`) runs `monitoring/drift_cusum.py prod ... --act`. On an alarm it switches the notes to the baseline
itself, with the alarm as the reason. Going back to Gemini is always a person's choice. Every switch to the
baseline (by hand, the Action, `deploy.sh --engine baseline` or the drift check) emails the alert address; switching
to `llm` doesn't. See [`MONITORING.md`](../MONITORING.md).

## The deploy gate

Every deploy first runs `deploy/gate/gate.py` for the engine being deployed. It re-runs no models: it reads the
logged test-set results in the repo (`2_summarization/tuning/results/`, `6_evaluation/action_items/results/`).
All checks must pass; thresholds are in `gate.json`.

| Group | Gemini (`llm`) | Baselines (`baseline`) |
|---|---|---|
| **fresh** | The prompt, schema and settings have the fingerprint the metrics were measured on, and the VM deploys the model the metrics were measured with | The TextRank and rules code and settings have the measured fingerprint |
| **summary** | Beats the TextRank default baseline on ROUGE-1 and BERTScore, AMI and synthetic | Tuned TextRank beats the default |
| **storyboard** | On the B slice (Time / People / Intent), at least as good as TextRank tuned and BART tuned, on ROUGE-1 and BERTScore | B slice ROUGE-1 beats the default |
| **regression** | No worse than the previous release prompt (v0) by more than 0.005 | — |
| **fairness** | AMI ROUGE-1 gap between gender groups ≤ 0.05 | — |
| **action items** | F1 ≥ rules and zero-shot, AMI and synthetic | Rules F1 above the floors |

These are the release decision rule of `RELEASE_PLAN.md`, section 2, as checks; `RELEASE_PLAN.md` section 0 lists them as the promotion gate.

- **When it fails:** the output (and the GitHub job summary) lists every failed check with its numbers, for
  example `B slice Time ROUGE-1 vs BART tuned: 0.341 >= BART tuned 0.355` ❌.
- **To deploy anyway:** give an override reason.
  - **From a computer:** `--override "<reason>"`.
  - **From GitHub:** the `override_reason` input. The run then waits in the `gate-override` environment until a
    listed reviewer approves it.
  - **Recorded:** every override goes in the deploy log with who, why and which checks failed.
- **After changing the prompt or the baselines:** the "fresh" check fails until the test evals are re-run and
  logged. Then update the fingerprints in `gate.json` (`python deploy/gate/gate.py --fingerprint`). The **Checks**
  workflow shows this on every push.

## Logs and monitoring

- **Logs (Cloud Logging, free up to 50 GB/month):** every container's output, through Docker's `gcplogs` driver.
  - **Where:** Console → **Logging → Logs Explorer**.
  - **Bridge:** `jsonPayload.container.name="/attendee-liveminutes-bridge-1"`.
  - **Bot:** `.../attendee-attendee-worker-local-1`.
  - **Deploys:** `jsonPayload.message:"liveminutes-deploy"`, or syslog with `liveminutes-deploy` in the VM's
    journal. Notes-engine switches show there only when made with `notes_engine.sh` (or the Action).
  - **Every notes-engine switch** (any way, with its reason), in the bridge's output:
    `live notes engine: <engine> (...), switched by ..., reason: ...`.
  - **Daily drift check:** `liveminutes-drift` (syslog), or `journalctl -t liveminutes-drift` on the VM.
  - **Watchdog restarts:** `liveminutes-watchdog`.
  - **Autoscaler decisions:** `liveminutes-scaler`.
  - **Bot servers:** resource **VM Instance** `liveminutes-launcher-*`. Their containers' output (the launcher and
    each meeting's bot) and `liveminutes-launcher` (boot).
  - **Database:** Cloud SQL's own logs, under resource **Cloud SQL Database** `liveminutes-db`.
- **Metrics:** the Ops Agent reports the VM's CPU, memory and disk (**Monitoring → Dashboards → VM Instances**).
  `logging/user/liveminutes/notes_errors` counts live-notes errors such as Gemini rate limits.
- **Alerts (email to `alert_email`):**
  - `https://<host>/health` failing for 10 minutes (uptime check every 5 min).
  - VM memory over 85% for 5 minutes.
  - The live notes switched to the baseline ("LiveMinutes notes fell back to the baseline"), with the reason: by
    hand or by the drift check. At most one email per 5 minutes; the incident closes itself after 30 minutes.
  - Budget at 50% and 100% of `monthly_budget_usd`.
- **Self-healing:**
  - **Containers:** Docker restarts one that exits.
  - **Hung stack:** the watchdog restarts it after 3 failed health checks.
  - **Host failure:** GCP restarts the VM, and `startup.sh` brings everything back.

## Autoscaling

**What scales:** the meeting bots, the only heavy part (one Chrome browser, ~2 GB each). The main VM, the website
and the bridge stay one instance each; they are light, and the bridge holds each meeting's live state.

**How a meeting gets a bot:** Send bot puts the bot on a queue (`bot_launcher_vm` in Redis). Any launcher with a free
slot takes it and starts the bot in its own container:
- **The main VM:** 1 slot.
- **Each bot server:** `bots_per_launcher` slots (2).

**The scaler** (`deploy/vm/scaler.py`, a service on the main VM) checks every 20 seconds:
- **Scale up:** when free slots < bots waiting + 1, it adds a bot server (up to `max_launchers`). So there's
  always **one free slot ready**: a new meeting never waits for a server to boot. A server takes ~2–3 minutes to
  be ready, and a server that's still booting already counts as free slots, so it never over-adds.
- **Scale down:** a bot server that has run no bot for **10 minutes** is drained (its launcher stops taking bots),
  then deleted 30 s later. This only happens if the remaining servers still leave a free slot.
  - **Never mid-meeting:** a server with a meeting on it is never removed.
  - **Late arrivals:** if a bot lands during the drain, the drain is undone.
- **Broken server:** one that never reports within 15 minutes is deleted, and replaced if still needed.
- **Every decision is logged:** `liveminutes-scaler` in Cloud Logging, or `status.sh`.

**What it costs:** with no meetings, or only one, there are no bot servers (main VM only). Bot servers exist only
while 2+ meetings run at once, at ~$0.07/hour each.

**Settings** (`terraform.tfvars`, then `setup.sh` and a deploy):

| Setting | Default | |
|---|---|---|
| `max_launchers` | 3 | the most bot servers at once (cost cap) |
| `bots_per_launcher` | 2 | meetings per bot server |
| `launcher_machine_type` | `e2-standard-2` | 2 vCPUs, 8 GB |
| `db_tier` | `db-f1-micro` | Cloud SQL size; `db-g1-small` if Attendee's database gets busy |

The decision rules are tested in `deploy/tests/test_scaler.py`: idle, scale-up, the limit, never removing a busy
server, drain then delete, keeping the needed spare, undoing a drain, and replacing a broken server.

## Troubleshooting

- **`deploy.sh` fails at the gate:** read the failed checks. Fix them, or `--override` with a reason.
- **The site doesn't answer right after the first deploy:** Let's Encrypt needs a minute to issue the certificate.
  Run `status.sh`, then look at the Caddy logs.
- **Sign-in says "403 Forbidden":** the Google account isn't in `allowed_emails` (or not yet a test user of the
  OAuth app).
- **The bot joins but there's no transcript:** check the Groq key (`set_secret.sh groq-api-key`, then deploy). Groq
  answered from this VM's IP when it was set up.
- **Notes stop updating:** usually the free Gemini key's daily quota. Use **Paid** in Send bot, or
  `notes_engine.sh baseline`.
- **A shell on the VM:** `gcloud compute ssh liveminutes --zone us-central1-a --tunnel-through-iap`, then
  `sudo -i`. The app is in `/mnt/data/app/repo`. For compose commands: `cd 1_ingestion/attendee && docker compose
  --env-file ../../.env -f dev.docker-compose.yaml -f ../compose.local.yaml -f ../../deploy/vm/compose.gcp.yaml ps`.
- **Restore from a snapshot** (only if you made one by hand): Console → **Compute Engine → Snapshots**: create a disk from one, then point
  `google_compute_disk.data` at it, or attach it by hand.
