# Monitoring

## Drift: live summaries

**AI feature:** the live meeting summary. Gemini `gemini-3.5-flash-lite` rewrites it every 30 s or 120 s of meeting
(picked in Send bot), from the new transcript lines plus the summary so far
([`2_summarization/llm/summarizer.py`](2_summarization/llm/summarizer.py), [`1_ingestion/notes.py`](1_ingestion/notes.py)).
**Owner:** Jithin Veeragandham.

Detector: [`monitoring/drift_cusum.py`](monitoring/drift_cusum.py). Its outputs, committed:
[`monitoring/drift_cusum_test.json`](monitoring/drift_cusum_test.json) (test split) and
[`monitoring/drift_cusum_prod.json`](monitoring/drift_cusum_prod.json) (the live app's meetings; an example
snapshot from before `ask_feedback` was added, so it has no `ask_feedback` field).

### 1. What drifts

| Kind | Source | Pattern | Example for LiveMinutes |
|---|---|---|---|
| **p(X)** | Our own pipeline in front of the model: the meeting platform, Attendee, Groq Whisper | **Sudden** | Teams changes its page and the speaker labels break: every line becomes "Unknown speaker". This already happened once: a clock mismatch inside Attendee's Teams bot, fixed by `1_ingestion/patches/teams-speaker-clock.patch`. Or Groq updates `whisper-large-v3-turbo` and the transcript changes. |
| **p(X)** | The meetings themselves | **Gradual** | New projects, product names and jargon; more speakers or longer meetings than the AMI and synthetic test meetings. Whisper mishears new names, and the summary inherits the errors. |
| **The model's behaviour (p(ŷ \| X))** | Google, behind the same model name | **Sudden** | Google updates the model behind `gemini-3.5-flash-lite` without a name change: same transcript in, different summary out (slide row 5). |
| **p(y \| X)** | The people reading the minutes | **Rare, gradual** | What a good summary is changes, e.g. teams want decisions listed separately, or shorter minutes. |

The two sudden ones are the most likely and the most damaging, so the detector is tuned to catch a step change.

### 2. Labels

- **Who:** the meeting's attendees. Every edit, delete and approval of the minutes is written to the meeting's
  append-only edit log, `sessions/<meeting>/edits.jsonl` ([`1_ingestion/ui/editlog.py`](1_ingestion/ui/editlog.py)),
  with who and when. Each attendee approves the minutes, or the organizer approves for everyone (recorded with a
  reason). An edited summary point is a label that the generated one was wrong. Approved minutes are a weak label
  that the rest was acceptable.
- **How long:** edits come during the meeting or soon after; approval usually within the day. Until then a
  meeting has no label.
- **Never labelled:**
  - meetings nobody edits or approves (silence is not a "correct" label);
  - meetings where someone said no to recording (everything is deleted, by design);
  - people who were discussed but absent (they can't correct anything);
  - Demo meetings (scripted).
- **Only on the test split** are there reference summaries, so BERTScore and ROUGE can only be computed there: the
  AMI human-written summaries and the synthetic meetings' references (the Week 8 test split).

### 3. Detector

One-sided **CUSUM** (slide 9) on z-scores against a reference window:
`S_t = max(0, S_{t-1} + z_t - k)`, alarm when `S_t > h`.
We use `k = 0.5σ` (δ) and `h = 5σ` (λ), in units of the reference spread:
- a 1σ step is found in roughly 10 meetings;
- with no drift, a false alarm comes about once in ~900 meetings (for normal data).

| | Test split (reference summaries) | Live app (no references) |
|---|---|---|
| **Signal** | Per-meeting BERTScore F1 of the live summary, 5 runs averaged per meeting | Per-meeting share of summary points people edited or deleted (from `edits.jsonl` and `notes.json`) |
| **Direction** | Alarm on a **drop** | Alarm on a **rise** |
| **Window** | Per meeting, accumulated; reference = the 20 meetings of each dataset with the deployed prompt | Per meeting, accumulated; reference = the first 20 meetings with live notes |
| **δ (k = 0.5σ)** | AMI 0.0047, synthetic 0.0038 BERTScore (σ = 0.0093 and 0.0076) | 0.5 × the reference σ of the edit rate (σ at least 0.01) |
| **λ (h = 5σ)** | AMI 0.0466, synthetic 0.0380 BERTScore | 5 × the reference σ |
| **Minimum n** | 20 meetings per dataset | 20 meetings with live notes before any alarm counts |
| **Expected delay** | ~10 meetings for a 1σ drop; 22 for the 0.8σ change replayed below | ~10 meetings after a sustained rise of 1σ |

**Run on the test split** (`.venv/bin/python monitoring/drift_cusum.py test`):

| Run | Stream | Result |
|---|---|---|
| A: in control | The 40 test meetings (20 AMI, 20 synthetic) with the deployed prompt | **No alarm.** Highest S = 2.30, threshold h = 5. |
| B: replayed change | The same 40, then the same meetings as answered by the previous prompt (v0): a real, measured change in the model's output on identical inputs, i.e. what a silent model update would look like | **Alarm at meeting 62, 22 meetings after the change.** Mean BERTScore dropped 0.8695 → 0.8628 (−0.007, under 1σ). |

The reference mean and σ come from the same 40 meetings that run A replays. So run A shows the threshold doesn't
fire on normal meeting-to-meeting variation, not an independent false-alarm rate.

**Run on the live app** (`python3 monitoring/drift_cusum.py prod <sessions>` on the server; only counts are
returned): 2 meetings with live notes so far, both approved, 0 of 2 and 0 of 5 summary points edited. That's
under the minimum of 20, so there is no baseline yet and the detector only reports the rates. It also reports
`ask_feedback`: Ask answers given and 👍 / 👎 votes (each person's latest per answer), summed over meetings, and the
share of 👎 (`down_share`, `null` until someone votes). No alarm uses it. A paused stretch of a meeting (Pause / Resume)
records nothing, so it adds no lines and no notes updates to judge.

**Why two signals.** In the live app there's no reference summary, so BERTScore can't be computed. The edit rate is
the only label-like signal there, and it needs volume. The test-split signal catches a change in the model itself
(e.g. Google updating the model): re-run the test evals for the deployed prompt (the same command as the deploy
gate's runs) **monthly, and whenever Google announces a model update**, then compare the new per-meeting BERTScore
with this reference (μ, and the λ = 5σ drop). That re-run is done by hand: nothing schedules it, and
`drift_cusum.py test` doesn't score new runs. It always replays the same logged results (band prompt, then v0), so
it alarms at meeting 62 every time: it shows the detector and the fallback working, not the model's current state.

### 4. Trigger

> **When** the share of summary points people edit or delete (*signal*) crosses the CUSUM threshold
> h = 5σ, with δ = 0.5σ above its baseline (*threshold*), accumulated per meeting over the meetings since the last
> reset, with at least 20 meetings with live notes in the baseline (*window*), **or** the monthly test-split re-run
> (by hand) drops past h = 5σ (AMI 0.0466 / synthetic 0.0380 BERTScore), **then**:
> 1. **automatically** (live-app alarm; for the test re-run, a person runs the same switch), the live notes fall back to the deterministic baseline (TextRank + rules), with no restart,
>    and an **email** goes to the alert address saying it happened and why. Next, a person:
> 2. re-runs the test evals to tell where the change is: a model change (scores drop on the fixed test split) or the
>    meetings (scores hold, edits rise);
> 3. then re-tunes the prompt, moves to another pinned model or rolls back the code (`deploy/scripts/deploy.sh --ref <commit>`),
>    and switches the notes back to Gemini (`deploy/scripts/notes_engine.sh llm`) once that passes the gate
>
> (*action*). **Owner:** Jithin Veeragandham. **Data:** the edit logs and approved minutes of the meetings in the window, plus the
> Week 8 test split. **Gate:** the new prompt or model passes the deploy gate (Week 11 decision rule, below)
> before it serves.

There's no retraining: we don't train Gemini. The actions are switching to the baseline, re-tuning the prompt,
changing the pinned model, or rolling back.

**How the automatic part works:**
- **Detecting:** `monitoring/drift_cusum.py --act`. On the server a daily timer runs the live-app check
  (`liveminutes-drift.timer`, 11:00 UTC, installed by `deploy/vm/up.sh`; its output goes to Cloud Logging as
  `liveminutes-drift`). There's no automated test-split re-run: `drift_cusum.py test --act` replays the fixed
  logged results and always fires, so it's the demonstration of the fallback (Testing, below), not a check.
- **Acting:** on an alarm it switches the live notes to the baseline, with the alarm as the reason.
- **Emailing:** the bridge logs `live notes engine: baseline (...), switched by ..., reason: ...`, and a Cloud
  Monitoring alert on that line (`deploy/terraform/monitoring.tf`, "LiveMinutes notes fell back to the baseline")
  emails the alert address with the reason. A switch by hand emails the same way: `notes_engine.sh baseline
  "<reason>"`, or Actions → Notes engine (no reason input there: the reason reads `switched by <GitHub user>`).
  Switching back to Gemini sends no email.
- **Why only the fallback is automatic:** it's safe (no API calls, no quota, deterministic), one command, and the
  baseline passed the same evals. It's reversible for new updates, not for the notes already written: the baseline
  rebuilds each running meeting's notes from its whole transcript, so the LLM's summary and action items there are
  replaced, and switching back to Gemini doesn't bring them back (Gemini goes on from the baseline's notes). Items a
  person already edited, approved or deleted are kept (`ui/editlog.py`). Changing the prompt or model, or going back to Gemini, stays with a person (section 6). An alarm can mean
  the model changed or only that the meetings are unusual, and only the test evals tell which.

### 5. Loop

- **Direct loop (avoided):** if approved minutes became evaluation data or prompt examples, the model's own output
  would shape how it's judged. They don't. The test split is fixed (its file hash is recorded in every run,
  `split_file_sha256`), and the AMI human-written summaries stay held out.
- **Carry-forward within a meeting:** each update rewrites the summary from the summary so far plus the new lines,
  so an early mistake can persist. People's edits are frozen: later LLM updates can't overwrite an edited or
  approved point (`ui/editlog.py`).
- **Across meetings:** only **approved** minutes go to the knowledge base (`adapters.minutes_approved`). A later
  meeting's summary never reads them.
- **Ask answers (the knowledge base):** people rate each answer 👍 / 👎 (`sessions/<id>/ask.jsonl`). The daily
  check reports the counts and the share of 👎 (`ask_feedback` in its output) next to the edit rate; it doesn't
  alarm on them yet (too few votes for a baseline).
- **The signal itself can drift:** people may stop correcting a summary they've learned to distrust. Then the edit
  rate falls while quality falls. So the monthly test-split re-run doesn't depend on users at all.

### 6. Human

**Jithin Veeragandham** gets the fallback email, and approves any new prompt or model (and the switch back to
Gemini) before it serves. Nothing deploys by itself: deploys are
run by hand (`deploy/scripts/deploy.sh` or the Deploy action).
- **Against:** the deploy gate ([`deploy/gate/gate.py`](deploy/gate/gate.py)), which encodes the Week 11 decision
  rule on the logged test runs:
  - ROUGE-1 and BERTScore per Storyboard B-slice group (Time, People, Intent) must not fall below the TextRank
    tuned and BART tuned rivals;
  - the engine must beat the TextRank default baseline on ROUGE-1 and BERTScore, AMI and synthetic;
  - no more than 0.005 regression against the previous release prompt (v0);
  - an AMI ROUGE-1 gap between gender groups of at most 0.05;
  - action-item F1 at least the rules and zero-shot baselines', AMI and synthetic;
  - the logged runs must match the prompt, schema and model being deployed (fingerprint).
- **Overrides:** a deploy that fails the gate can only go out with an override. The override shows why it failed,
  requires a written reason, and needs an approval in GitHub's `gate-override` environment. Both are logged.

### Testing it (repeat before a demo)

**1. The drift check fires.** On a laptop with the repo's `.venv`; no network, no API key needed (~5 s):

```bash
.venv/bin/python monitoring/drift_cusum.py test          # detect only
.venv/bin/python monitoring/drift_cusum.py test --act    # detect, then fall back on the live site (needs gcloud access)
```

Expected: `A in control: 40 meetings, max S = 2.30, alarm: None`,
`B replayed change at meeting 41: ... alarm at meeting 62, delay 22 meetings` and
`ALARM: summary quality (BERTScore) dropped; CUSUM S = 5.9 > h = 5 at meeting 62`. With `--act`, also
`ACTION: switching the live notes to the baseline (...)` and the switch's answer `"engine": "baseline"`. It rewrites
`monitoring/drift_cusum_test.json` with the same numbers. In the JSON, `B_replayed_change.S` is the score path:
near 0 until meeting 41, then climbing past 5 at meeting 62.

**2. The fallback shows on a meeting page (automated).** A browser test runs a meeting with a scripted LLM,
switches the notes engine to the baseline and back, and checks the page each time (~30 s, no API key):

```bash
.venv/bin/python -m pytest 1_ingestion/tests -m e2e -k switching_to_the_baseline
```

Expected: `1 passed`. It checks:
- the summary's model chip reads `Model: …`, then amber `Fallback: TextRank + rules`, then `Model: …` again;
- the organizer's update list (Activity tab → Live notes) labels the update made during the switch **Baseline**.

**3. The same, live, on the deployed site** (needs a real meeting where everyone said yes to recording):
1. Send the bot with **Live notes update every: 30 seconds**. Open the meeting at `/live/<meeting>`. Talk until
   the first summary appears: the chip says `Model: gemini-3.5-flash-lite`.
2. Run `.venv/bin/python monitoring/drift_cusum.py test --act`. The drift check fires and switches the notes to
   the baseline by itself (~10-15 s). The chip turns amber `Fallback: TextRank + rules` within a second after
   that, with no reload.
3. Within a few minutes the alert address gets the email "LiveMinutes notes fell back to the baseline", with the
   reason (the alarm). (Cloud Monitoring sends at most one per 5 minutes.)
4. Keep talking: within one update (≤ 30 s) the summary is rewritten by the baseline, and the Activity tab's
   Live notes list shows that update as **Baseline**.
5. Switch back: `deploy/scripts/notes_engine.sh llm`. The chip returns to `Model: …`. The notes stay the
   baseline's until Gemini rewrites them: the LLM's earlier action items don't come back (section 4).

The switch applies to every running meeting, so do it when no one else is in one. `deploy/scripts/notes_engine.sh`
with no argument shows which engine runs now.

**4. The automatic fallback and its email, end to end** (no meeting needed; ~5 min; run when no meeting is
running, since the switch applies to every running meeting). Needs `gcloud` signed in to the project.

1. Fire the alarm and let it act:

   ```bash
   .venv/bin/python monitoring/drift_cusum.py test --act
   ```

   Expected, within ~15 s:
   - `ALARM: summary quality (BERTScore) dropped; CUSUM S = 5.9 > h = 5 at meeting 62, ...`
   - `ACTION: switching the live notes to the baseline (drift alarm (test-split replay): ...)`
   - the server's answer, `{"engine": "baseline", ..., "model": "baseline:TextRank + rules", ...}`

2. Check the live site is on the baseline: `deploy/scripts/notes_engine.sh` (no argument) shows `"engine": "baseline"`.
   Any open meeting page shows the amber chip `Fallback: TextRank + rules`.

3. Check the log line the email rule watches (it can take a minute to appear):

   ```bash
   gcloud logging read 'jsonPayload.container.name="/attendee-liveminutes-bridge-1" AND jsonPayload.message:"live notes engine: baseline" AND jsonPayload.message:"reason:"' --freshness=15m --limit 1 --format="value(timestamp,jsonPayload.message)"
   ```

   Expected: `live notes engine: baseline (baseline:TextRank + rules), switched by this server, reason: drift alarm (test-split replay): BERTScore CUSUM 5.9 > 5 at meeting 62`.

4. Check the email: within ~10 minutes the alert address (`alert_email` in `deploy/terraform/terraform.tfvars`)
   gets **"LiveMinutes notes fell back to the baseline"**, with the reason. Cloud Monitoring sends at most one per
   5 minutes, and also lists it under Monitoring → Alerting → Incidents. If nothing arrives, check that incident
   list and the alert policy "LiveMinutes notes fell back to the baseline".

5. Switch back to Gemini, as the person deciding (section 6):

   ```bash
   deploy/scripts/notes_engine.sh llm "end of the monitoring test"
   ```

   Expected: `{"engine": "llm", ..., "model": "gemini:gemini-3.5-flash-lite", ...}`; the chip returns to `Model: …`.
   No email for this one: the alert only watches switches to the baseline.
   The alarm run rewrites `monitoring/drift_cusum_test.json` with the same numbers; `git checkout -- monitoring/drift_cusum_test.json`
   undoes that if git shows it changed.

Last run: 2026-12-07, 18:02 UTC. The alarm fired, the site switched within ~7 s, the log line was there with its
reason, and the email arrived. Then it switched back.

**5. The live-app signal.** It reads the server's meetings and prints only counts:

```bash
gcloud compute scp monitoring/drift_cusum.py liveminutes:/tmp/ --zone us-central1-a --tunnel-through-iap
gcloud compute ssh liveminutes --zone us-central1-a --tunnel-through-iap \
  --command "sudo python3 /tmp/drift_cusum.py prod /mnt/data/app/repo/1_ingestion/sessions" > monitoring/drift_cusum_prod.json
```

Expected (Dec 2026): 2 meetings with live notes, edit rate 0. That's under the minimum of 20, so it reports
`no baseline yet`. The output also has `ask_feedback: {answers, up, down, down_share}` (the committed
`drift_cusum_prod.json` predates that field; running this overwrites it). On the server the daily
timer runs the same check with `--act`; to see its last run:
`gcloud compute ssh liveminutes --zone us-central1-a --tunnel-through-iap --command "journalctl -t liveminutes-drift -n 20"`.
