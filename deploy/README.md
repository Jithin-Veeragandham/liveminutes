# Deployment (Google Cloud)

LiveMinutes runs on one Google Cloud VM with the same Docker stack as a laptop: Attendee (bot, API, scheduler,
Postgres, Redis) plus our bridge. Caddy serves HTTPS in front of it, and oauth2-proxy handles Google sign-in.
Everything is in this folder, and the cloud resources are Terraform. Nothing deploys automatically: a person
always starts a deploy, from a computer or from GitHub.

| | |
|---|---|
| **Site** | `https://<static-ip>.sslip.io` (`terraform output url`) |
| **Organizer pages** (`/live`, Send bot, Share, End) | Google sign-in, only for the accounts in `allowed_emails` |
| **Participant pages** (`/m/<meeting>`) | Public; protected by each meeting's access code, as on a laptop |
| **Cost** | ~$31/month from the free-trial credit (e2-medium VM ~$24, disks ~$3, IP ~$3.6). Stopping the VM brings it to ~$7 |

## Contents

```
deploy/
  README.md            this file
  HANDOFF.md           one-time GitHub setup for the repo owner (variables, environments, approvers)
  terraform/           every cloud resource (Infrastructure as Code)
    main.tf              APIs, static IP, firewall, VM, data disk + daily snapshots
    secrets.tf           Secret Manager (API keys, OAuth client, generated secrets, allowed emails)
    github.tf            Workload Identity Federation: GitHub Actions deploy without any key
    monitoring.tf        uptime check, alerts (down, memory), notes-error metric, budget
    variables.tf, outputs.tf, terraform.tfvars.example
  vm/                  what runs on the VM
    startup.sh           every boot: data disk, Docker (logs to Cloud Logging), Ops Agent, watchdog, start the app
    up.sh                one deploy: install code, .env from Secret Manager, first-time Attendee setup, build, start
    watchdog.sh          every minute: restart the stack if /health fails 3 times in a row
    compose.gcp.yaml     cloud additions to the laptop compose files: Caddy, oauth2-proxy, restart policies
    Caddyfile            HTTPS + who can reach what
  gate/                the deploy gate
    gate.py, gate.json   checks the logged test metrics before a deploy (below)
  scripts/             run from a computer; the GitHub Actions run the same scripts
    setup.sh             create or update the cloud resources (terraform apply)
    set_secret.sh        store an API key or the OAuth client in Secret Manager
    deploy.sh            gate, upload, start
    notes_engine.sh      switch the live notes between Gemini and the baselines (rollback)
    status.sh            what runs: commit, engine, health, containers, memory, last deploys
    vm.sh                stop / start the VM
    ci_install.sh        test dependencies for GitHub Actions
.github/workflows/
  deploy.yml           Deploy (manual)
  notes-engine.yml     Notes engine (manual)
  ops.yml              Ops: status, stop, start (manual)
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
 bridge ◀─wss audio── Attendee worker (Chrome bot in the meeting) ── Attendee app / scheduler / Postgres / Redis
 bridge ──▶ Groq (speech to text), Gemini (live notes; free or paid key per meeting)
```

- **One VM** (`e2-medium`: 2 vCPUs, 4 GB), Debian 12, in `us-central1-a`.
  - **Memory:** the Chrome bot uses ~2 GB per meeting, and the rest of the stack ~0.8 GB.
  - **Swap:** a 2 GB swap file absorbs peaks.
- **Data disk** (`liveminutes-data`, 30 GB, at `/mnt/data`) holds everything worth keeping:
  - Docker's images and volumes (Postgres, Redis), the app, the transcripts and the certificates.
  - It survives a VM rebuild, Terraform refuses to delete it, and it's snapshotted daily (kept 7 days).
- **Only ports 80 and 443 are open.** SSH goes through IAP (`gcloud compute ssh --tunnel-through-iap`) and needs
  a Google account with access to the project. Attendee's own pages never leave the VM.
- **Organizer pages:** the bridge serves them only to requests that carry `X-LM-Organizer-Secret`.
  - Caddy adds that header only after oauth2-proxy confirms the sign-in, and strips it from all other traffic.
  - On a laptop the secret is empty, so nothing changes there (`1_ingestion/ui/access.py`).
- **Secrets** live in Secret Manager. `up.sh` writes them into the VM's `.env` on each deploy.
  - **API keys and the OAuth client** are added with `set_secret.sh`, so they never enter Terraform's state.
  - **Generated secrets** (cookie, organizer header) are made by Terraform.
- **Code delivery:** the code reaches the VM as `git archive <commit>`, which contains only committed files, never
  `.env` or local transcripts. The images are built on the VM, so there's no registry.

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
| Switch live notes to the baselines, no restart | `deploy/scripts/notes_engine.sh baseline` | **Notes engine**, `baseline` |
| Switch live notes back to Gemini | `deploy/scripts/notes_engine.sh llm` | **Notes engine**, `llm` |
| See what runs | `deploy/scripts/status.sh` | **Ops**, `status` |
| Stop / start the VM (save credit) | `deploy/scripts/vm.sh stop` / `start` | **Ops**, `stop` / `start` |
| Change an API key | `deploy/scripts/set_secret.sh <name>`, then deploy | — |
| Add or remove someone who may sign in | edit `allowed_emails` in `terraform.tfvars`, `setup.sh`, then deploy | — |
| Change machine size, alerts, budget | edit `deploy/terraform/*.tf` or `terraform.tfvars`, then `setup.sh` | — |

**Meeting page features in the cloud:**
- **Send bot:** the dialog has a **Gemini key** choice: **Paid** (the default here) or **Free** (~500 updates a
  day). That meeting's notes use the key picked.
- **End:** on a running meeting's header, the organizer's **End** button makes the bot leave. The meeting then
  ends as usual: last notes update, everything kept.

## Rollback

There are two independent ways back.

1. **Notes engine (fast, no restart):** `notes_engine.sh baseline` (or the **Notes engine** workflow) makes every
   meeting's live notes come from the deterministic baselines from its next update, meetings in progress
   included:
   - **Summary:** tuned TextRank over the meeting so far.
   - **Action items:** the phrase rules.

   It needs no API key and no quota, and gives the same output for the same transcript. `notes_engine.sh llm`
   switches back: Gemini continues from the notes as they are. The choice survives restarts
   (`sessions/.notes_engine`).

   Test-set scores of what you switch to (from the deploy gate):

   | | Gemini (live, 120 s) | Baselines |
   |---|---|---|
   | Summary ROUGE-1 / BERTScore, AMI | 0.416 / 0.863 | 0.321 / 0.820 |
   | Summary ROUGE-1 / BERTScore, synthetic | 0.497 / 0.876 | 0.419 / 0.840 |
   | Action items F1, AMI / synthetic | 0.16 / 0.87 | 0.08 / 0.66 |

2. **Code:** `deploy.sh --ref <older commit>` redeploys any earlier commit. `status.sh` and the deploy log show
   what ran when.

There's no automatic fallback: a person chooses the engine, at deploy time (`--engine`) or with the switch.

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

These are the release decision rule of `RELEASE_PLAN.md`, section 2.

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
  - **Deploys and notes-engine switches:** `jsonPayload.message:"liveminutes-deploy"`, or syslog with
    `liveminutes-deploy` in the VM's journal.
  - **Watchdog restarts:** `liveminutes-watchdog`.
- **Metrics:** the Ops Agent reports the VM's CPU, memory and disk (**Monitoring → Dashboards → VM Instances**).
  `logging/user/liveminutes/notes_errors` counts live-notes errors such as Gemini rate limits.
- **Alerts (email to `alert_email`):**
  - `https://<host>/health` failing for 10 minutes (uptime check every 5 min).
  - VM memory over 85% for 5 minutes.
  - Budget at 50% and 100% of `monthly_budget_usd`.
- **Self-healing:**
  - **Containers:** Docker restarts one that exits.
  - **Hung stack:** the watchdog restarts it after 3 failed health checks.
  - **Host failure:** GCP restarts the VM, and `startup.sh` brings everything back.

## Scaling (what this setup can and can't do)

- **One VM runs several meetings at once:** each meeting is one Chrome bot of ~2 GB. On `e2-medium` that means
  about one meeting at a time with headroom, or two with swap.
- **More meetings at once:** change `machine_type` (for example `e2-standard-4`, 16 GB, ~4–6 meetings, ~$100/month)
  and run `setup.sh`. The VM restarts once, and the data disk stays.
- **Automatic horizontal scaling** (adding VMs as meetings start) needs the state off the VM: Postgres in Cloud SQL,
  Redis in Memorystore, transcripts in Cloud Storage. Then the bot workers can run in an autoscaled instance group.
  That's ~$45+/month more than the free credit comfortably covers, so it's left for after the MVP.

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
- **Restore from a snapshot:** Console → **Compute Engine → Snapshots**: create a disk from one, then point
  `google_compute_disk.data` at it, or attach it by hand.
