# Handoff: what the repo owner needs to set up on GitHub

These steps let the GitHub Actions deploy LiveMinutes to Google Cloud. Only the owner of
`Jithin-Veeragandham/liveminutes` can do them, because GitHub doesn't give collaborators on a personal repo admin
rights. It takes about 5 minutes, all under the repo's **Settings** tab, and you only do it once.

Nothing here costs money or gives anyone access to Google Cloud. GitHub never holds a password or key: the
workflows sign in to Google Cloud with a short-lived token that only works for this repo
(Workload Identity Federation).

## 1. Repository variables (3 values)

**Settings → Secrets and variables → Actions → Variables tab → New repository variable**, once for each row.
They are *variables*, not secrets: none of them is a password.

| Name | Value |
|---|---|
| `GCP_PROJECT` | `project-eb4d032b-c590-43fb-93e` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | `projects/784584240218/locations/global/workloadIdentityPools/github/providers/github-actions` |
| `GCP_SERVICE_ACCOUNT` | `liveminutes-deployer@project-eb4d032b-c590-43fb-93e.iam.gserviceaccount.com` |

## 2. Environment `production`: normal deploys

**Settings → Environments → New environment** → name `production` → **Configure environment**:

- **Deployment branches and tags:** choose **Selected branches and tags** → **Add deployment branch or tag rule**
  → `main`. Then only workflows run from `main` can deploy. An older commit can still be deployed (the workflow's
  `ref` input), but the workflow itself must come from `main`.
- **Required reviewers:** leave this off. Deploys are already started by hand, and they only reach this
  environment when the deploy gate passes.
- **Save protection rules.**

## 3. Environment `gate-override`: deploying when the gate fails

This is the "someone has to allow it" step. When the deploy gate fails (for example, a ROUGE score below the
baseline), the workflow stops and shows which checks failed and why. It can only go ahead if someone runs it again
with an **override reason** *and* a reviewer listed here approves it.

**Settings → Environments → New environment** → name `gate-override` → **Configure environment**:

- **Required reviewers:** tick it, then add the people allowed to approve an override: `veera-jithin`, yourself,
  and anyone else (up to 6).
- **Prevent self-review:** tick it, so the person who starts the override can't approve it themselves.
- **Deployment branches and tags:** **Selected branches and tags** → `main`.
- **Save protection rules.**

## 4. Turn overrides on

**Settings → Secrets and variables → Actions → Variables → New repository variable**:

| Name | Value |
|---|---|
| `GATE_OVERRIDE_READY` | `true` |

Until this variable exists, the workflow refuses every override. Without it, an override would go through
unapproved: GitHub creates a missing environment automatically, with no reviewers.

## 5. Optional: require the checks before merging

**Settings → Branches → Add branch protection rule** (or **Rules → Rulesets**) for `main` → **Require status
checks to pass** → add `tests`, `gate (llm)` and `gate (baseline)`. They come from the **Checks** workflow, which
runs on every push and pull request and deploys nothing. The check names show up in the list after the workflow
has run once.

## How it's used afterwards

Everything is under the **Actions** tab → pick the workflow → **Run workflow**. Nothing deploys on its own; the only workflow that runs by itself is **Checks** (below), and it deploys nothing.

| Workflow | What it does |
|---|---|
| **Deploy** | Runs the tests and the deploy gate, then deploys. Inputs: `engine` (`llm` = Gemini, `baseline` = TextRank + rules), `ref` (a commit or branch, for rolling back code), `override_reason` (only when the gate fails; needs approval) |
| **Notes engine** | Switches the live notes between Gemini and the baselines on the running site, without a restart. This is the quick rollback. A switch to the baselines emails the alert address |
| **Ops** | `status` shows what's running; `wake` starts the VM and waits until the site answers; `stop` / `start` turns the VM off and on to save credit |
| **Checks** | Runs by itself on every push and pull request: the tests plus the gate for both engines. Deploys nothing |

**When an override is waiting:** the run shows **Waiting for review**. A reviewer opens it, reads the gate summary
(every failed check, with its numbers) and the reason given, then clicks **Review deployments → gate-override →
Approve and deploy** (or Reject). The override is also written to the VM's deploy log.

Everything can also be done from a computer without GitHub: see `deploy/README.md`.
