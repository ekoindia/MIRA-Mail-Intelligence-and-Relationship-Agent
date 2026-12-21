---
name: mira-email-sending
description: Operate, verify and troubleshoot MIRA's report email sending (Daily, Weekly, Monthly and SBI Kiosk Growth digests sent from the connected Eko Gmail mailbox to SBI officials). Use when asked to check whether today's reports went out, send or draft a report manually, turn an autosend cycle on or off, recover a missed run, investigate duplicate or missing mail, or check sending health on the live server, or work with the data-quality feedback loop on the Suggestions page (duplicate CSP rows, unreadable sheet, unrecorded sends, broken template links). Not for the incoming-mail subsystem (triage, acknowledgement drafts, the self-improving reply-draft loop, limit forwarding: see the mira-reply-learning skill) or for editing template designs.
---

# MIRA Email Sending

| | |
| --- | --- |
| Owner | Prachi Sundaram |
| System | MIRA report automation for Eko Bharat Ventures' SBI Kiosk Banking / BC network |
| Code | `app5/` (FastAPI backend), `web/` (React frontend) |
| Live instance | Rack server `122.176.147.78`, code at `/home/prachi/MIRA_Email_Automation`, systemd service `mira-backend` |
| Full technical reference | `CLAUDE.md` at the repo root |
| Related skill | `mira-reply-learning` (self-improving acknowledgement drafts for incoming mail) |
| Last reviewed | 18 Dec 2026 |

MIRA reads the live Google Sheets "Calling Sheet", computes figures for each recipient, and sends **one combined email per recipient per frequency and org level** through the connected Gmail account. This skill covers checking, sending, switching and recovering that sending safely.

**This is production.** The mailbox is real and the recipients are real SBI officials. A mail that has left cannot be recalled, and a link baked into it cannot be fixed afterwards.

---

## 1. Rules that are never broken

1. **Read before you write.** Run the health check (section 5.1) before any send, toggle change or recovery.
2. **Preview one sample** and read it before any bulk send. Confirm no literal `{{...}}` text is left in it.
3. **Never send twice.** Do not work around `services/send_guard.py`. If a guard marker says a report already sent today, it is not sent again.
4. **Never enable any autosend toggle on a local machine.** Toggle states described here are the server's.
5. **Never send stale data.** If the freshness gate says the sheet has not changed, the run is skipped on purpose; do not bypass it.
6. **Paused reports stay paused.** Reports in `report_aggregation_service.NOT_YET_AUTOMATED_REPORTS` (Re-KYC & Inoperative Accounts, CSP Physical Camp, Server Issue, Inputs for Month-on-Month Growth) have no honest data source. They are never sent with made-up numbers.
7. **Trust the database, not a run's own summary.** After any send, count the real rows (section 5.5).
8. **Secrets stay out of chat, tickets and commits.** Values in `app5/.env`, the Gmail token and passwords are never pasted anywhere. Show variable names only.
9. **Manage the backend only with systemd** (`sudo systemctl restart mira-backend`). Never with pm2: that once caused a crash loop.
10. **Ask the owner before** turning a cycle on or off, sending a missed report late, or changing any report's delivery mode.

---

## 2. How sending works

```
Calling Sheet (Google Sheets)
        |
        v
Freshness gate --- unchanged since last confirmed-fresh run? --> skip (no mail)
        |
        v
Aggregators per report  -->  Combined digest per (frequency, org level)
        |                         one email per recipient, template resolved
        v
Growth comparison (Weekly only, against last week's snapshot)
        |
        v
run_distribution_job: render -> draft or send via Gmail -> EmailLog rows
        |                                 |
        v                                 v
Weekly snapshot saved            send_guard marker written (autosend runs)
```

| Piece | File | What it does |
| --- | --- | --- |
| Sheet reader | `app5/services/calling_sheet_service.py` | Reads the Calling Sheet; every column is found by header name or pattern on every call, never by position |
| Freshness gate | `app5/services/calling_sheet_freshness_service.py` | Hashes the sheet; `check_freshness`, `is_confirmed_fresh_today` |
| Aggregators | `app5/services/report_aggregation_service.py` | Metric maths per report (`AGGREGATORS`) |
| Combined digest | `app5/services/combined_digest_service.py` | `send_combined_digest`, `automated_reports_for_level`, `resolve_digest_template_id` |
| Per-report send (Daily) | `app5/services/report_send_service.py` | `send_report_now` |
| Batch sender | `app5/services/email_service.py` | `run_distribution_job`: paced sending, `EmailLog` rows, `Card_Mode` |
| Growth | `app5/services/growth_service.py` | Week-over-week comparison; baseline older than 10 days is rejected |
| Snapshots | `app5/services/snapshot_service.py` | Weekly baselines |
| Duplicate guard | `app5/services/send_guard.py` | JSON markers in `app5/data/send_guard/autosend_started_<date>.json` |
| Daily + SBI Kiosk cycles | `app5/services/autosend_service.py` | Polls every minute |
| Weekly cycle | `app5/services/weekly_autosend_service.py` | Mondays only |
| Toggles | `app5/services/automation_settings_service.py` | `AppSetting` rows |
| Scheduler | `app5/services/scheduler_service.py` | 1-minute pollers, 30-minute suggestions scan |
| Gmail | `app5/services/gmail_auth.py`, `gmail_service.py` | OAuth client, draft and send |
| Data-quality alerts | `app5/services/suggestion_service.py` | Duplicate CSP rows, unreadable sheet, send with no record |

**Org levels:** Branch, RBO, LHO, Corporate Center, AO, plus an isolated "Internal" level for the SBI Kiosk Growth report.

**Template resolution:** a level with one automated report uses that report's `default_template_id`. A level with two or more uses the template whose name matches exactly, for example `"Weekly RBO Update"`. If `default_template_id` is NULL, that level cannot send.

---

## 3. Automation cycles

| Cycle | Toggle (`AppSetting` key) | When it runs | Changed from | Notes |
| --- | --- | --- | --- | --- |
| Daily | `autosend_enabled` | Every day, including Monday (`autosend_skip_weekdays` is empty) | Scheduler page, or `PATCH /api/automation/autosend` | Fetch from `AUTOSEND_FETCH_TIME`, send from `AUTOSEND_SEND_TIME` (defaults 10:15 and 10:30, server `.env` may differ); rechecks hourly until the sheet is fresh |
| SBI Kiosk Growth | same `autosend_enabled` | Daily, with the Daily cycle | Same as Daily | Second freshness gate on the Circle Dashboard |
| Weekly | `weekly_autosend_enabled` | **Mondays only** | **Database only: no UI button and no API route** (section 5.4) | Real send to every level, RBO included (`bypass_rbo_safety_net=True`), subject to each report's `delivery_mode` |
| Monthly | none | Never automatic | Scheduler page, manual | Always triggered by a person |

**Weekly baseline:** even with Weekly autosend off, `check_and_run_weekly_baseline_capture` saves a baseline snapshot every Monday after the send time, if the sheet is fresh. It never sends mail.

**Draft vs send:** set per report in `ReportMaster.delivery_mode` (`draft` or `send`). The manual Scheduler-page path for Weekly/Monthly still forces RBO and AO recipients to draft. The Weekly autosend path does not.

---

## 4. Server access

```bash
ssh <your-user>@122.176.147.78
cd /home/prachi/MIRA_Email_Automation/app5
```

Python one-offs on the server use the project venv: `venv/bin/python - <<'EOF' ... EOF`. Add `2>&1 | grep -v -i warning` to hide library warnings.

The web app is at `https://122.176.147.78/mira/`. The certificate is self-signed, so a browser shows a warning.

---

## 5. Standard operating procedures

### 5.1 Health check (read-only, run first)

```bash
cd /home/prachi/MIRA_Email_Automation && git log -1 --oneline && cd app5 && venv/bin/python - <<'EOF' 2>&1 | grep -v -i warning
import os
from datetime import date
from sqlalchemy import func
from config import settings
from database.db import get_db
from database.models import AppSetting, ReportMaster, DistributionJob, EmailLog
from database.snapshot_models import WeeklyReportSnapshot
from services import send_guard
with get_db() as db:
    s = {r.key: r.value for r in db.query(AppSetting).all()}
    for k in ["autosend_enabled", "weekly_autosend_enabled", "autosend_skip_weekdays",
              "autosend_last_sent_date", "weekly_autosend_last_sent_monday",
              "weekly_baseline_last_captured_monday"]:
        print(f"{k} = {s.get(k)}")
    print("fetch/send time:", settings.autosend_fetch_time, settings.autosend_send_time)
    print("guard markers today:", sorted(send_guard.autosend_reports_started_today()))
    print("--- Reports (frequency | mode | levels | template)")
    for r in db.query(ReportMaster).order_by(ReportMaster.frequency, ReportMaster.report_name):
        print(f"{r.frequency} | {r.report_name} | active={r.is_active} | {r.delivery_mode} | {r.org_levels} | tpl={r.default_template_id}")
    print("--- Last 8 jobs")
    for j in db.query(DistributionJob).order_by(DistributionJob.id.desc()).limit(8):
        counts = dict(db.query(EmailLog.status, func.count()).filter(EmailLog.job_id == j.id).group_by(EmailLog.status).all())
        print(j.id, j.created_at, j.status.value, f"total={j.total_recipients} sent={j.sent_count} failed={j.failed_count}",
              {k.value: v for k, v in counts.items()}, "scheduled" if j.is_scheduled_run else "manual")
    print("--- Weekly snapshots (latest 4)")
    for d, n in (db.query(WeeklyReportSnapshot.report_date, func.count())
                 .group_by(WeeklyReportSnapshot.report_date)
                 .order_by(WeeklyReportSnapshot.report_date.desc()).limit(4)):
        print(d, n)
print("gmail token present:", os.path.exists("data/gmail_token.json"))
EOF
```

Read the output against this checklist:

- [ ] Server commit matches the latest commit on `main`
- [ ] Toggles are in the state the owner expects
- [ ] Every active report with a frequency has a template (`tpl` is not `None`); paused reports are not active for sending
- [ ] Today's jobs show `sent` equal to `total` and `failed=0`
- [ ] No report appears in the guard markers without a matching job (that is the 4 Nov 2026 failure shape)
- [ ] Gmail token is present
- [ ] Latest weekly snapshot is no older than 10 days if a Weekly run is coming

Also check:

```bash
systemctl status mira-backend --no-pager | head -5
sudo journalctl -u mira-backend --since today | grep -iE "autosend|weekly|fresh|error|exception" | tail -40
```

### 5.2 Preview one sample before any bulk send

1. Open the Templates page and preview the template for one real recipient of each level being sent, or render it with the same context the sender uses.
2. Read the subject and the body. Check names, numbers, dates and the "Previous Week" labels.
3. Confirm there is no literal `{{`, `}}` or `{{#if` text. Nested `{{#if}}` blocks are not supported and leak into mail.
4. Click one metric card link and confirm it opens the detail page. Links are built from `PUBLIC_BASE_URL` in the server `.env`.

### 5.3 Send or draft manually

From the web app: **Scheduler page → choose the frequency → Draft or Send**.

The button calls `POST /api/reports/send-by-frequency` with `{"frequency": "Daily" | "Weekly" | "Monthly", "mode": "draft" | "send"}`.

- **Daily:** one run per Daily report through `send_report_now`.
- **Weekly / Monthly:** one combined email per recipient level through `send_combined_digest`. RBO and AO stay drafts on this path.
- A level is **skipped, not failed** when the sheet is not fresh, the level has no automated report, or it has no recipients. The response lists the reason.
- Manual sends are **not** covered by the autosend duplicate guard. Run the health check first and confirm the report has not already gone out today.

Prefer `draft` when unsure. Drafts appear in the connected mailbox for a person to review and send.

### 5.4 Turn a cycle on or off

**Daily and SBI Kiosk Growth:** Scheduler page toggle, or `PATCH /api/automation/autosend` with `{"enabled": true | false}`.

**Weekly:** there is no UI button. On the server:

```bash
cd /home/prachi/MIRA_Email_Automation/app5 && venv/bin/python - <<'EOF' 2>&1 | grep -v -i warning
from database.db import get_db
from services.automation_settings_service import get_weekly_autosend_enabled, set_weekly_autosend_enabled
ENABLE = True   # set False to switch off
with get_db() as db:
    set_weekly_autosend_enabled(db, ENABLE)
with get_db() as db:
    print("weekly_autosend_enabled =", get_weekly_autosend_enabled(db))
EOF
```

No restart is needed: the pollers read the toggle every minute.

Before switching Weekly on, tell the owner:
- The first run is the **next Monday**. Switching it on mid-week sends nothing that week.
- It **really sends** to every level, RBO included, for reports whose `delivery_mode` is `send`.
- If the latest weekly snapshot is older than 10 days, the first email shows "Starts from next week's report" instead of growth figures.

### 5.5 Verify after a send

1. Run the health check again. For the new job, `sent` must equal `total`, and EmailLog rows must show `Sent`, not `Pending`, `Failed` or `Retrying`.
2. A batch send keeps its rows in one long transaction, so a job can look "missing" until the whole batch finishes. Wait for it to finish before deciding it failed.
3. Compare the job count with the connected mailbox's Sent folder for the same time window. The two must agree.
4. Check the Suggestions page (Outgoing tab) for new data-quality alerts.

### 5.6 Recover a missed run

| Missed | What to do |
| --- | --- |
| Daily, same day | Fix the cause (sheet not fresh, token expired, backend down). The cycle retries hourly once fresh. If the send time has passed and the owner agrees, send from the Scheduler page. |
| Daily, earlier day | Do not back-send. The sheet now holds newer numbers, so an old day cannot be rebuilt honestly. |
| Weekly, sent late in the same week | **Ask the owner first.** A Monday baseline is captured even when Weekly is off, so a Tuesday send compares against Monday: the "Previous Week" growth would cover one day. The late send also becomes next week's baseline. Usually it is better to wait for the next Monday. |
| Monthly | Send manually from the Scheduler page once the data is final. |

---

## 6. Data-quality feedback loop (Suggestions feed)

MIRA checks its own data and sending every 30 minutes and raises a card on the **Suggestions page → Outgoing Reports** tab when something is wrong. When the problem is fixed at its source, the next check closes the card by itself. Detection is read-only: the loop never drafts or sends mail and never edits the Calling Sheet.

```
every 30 min (suggestions_poller) or "Rescan now"
        |
        v
detectors run (read-only) --- problem found ---> card raised: pending, "Detected" time, Reason line
        |                                               |
        |                                     a person fixes it at the source
        |                                     (sheet owner, RM, maintainer)
        v                                               |
next scan no longer sees it  <--------------------------+
        |
        v
card marked "resolved" by auto-check, with the time it was checked
(if the same problem comes back later, a fresh card is raised)
```

**Outgoing detectors**

| Category | What it detects | Severity | How it closes |
| --- | --- | --- | --- |
| `data_sheet_unreadable` | MIRA cannot parse the Calling Sheet (renamed column, Google disconnected). Every report fails at its next send. | Critical | Automatically, once the sheet reads again |
| `data_dup_csp` | One CSP ID on more than one Calling Sheet row. Lists the rows, the RM email to contact, the DC to Cc, and a ready message. Until fixed, MIRA keeps the row with more loan leads. | Warning | Automatically, once the sheet no longer repeats the ID |
| `send_unrecorded` | The duplicate-send guard saw a report send mail today, but no job was recorded (the 4 Nov 2026 rollback shape). | Critical | Manually: check Gmail Sent and the backend log, then dismiss. Never resend before checking. |
| `template_fk_null` | A level cannot resolve its digest template (found with the real `resolve_digest_template_id`). | Critical | **Approve** re-links `default_template_id` to the template found by name. The only one-click auto-fix on this tab. |
| `duplicate_draft_batch` | The same report was drafted more than once on one day. | Warning | Manually: clean up extra drafts in Gmail by hand, then dismiss. Never auto-applied. |

**How the feed behaves**

- Only cards detected on or after `FEED_START_UTC` (5 Nov 2026, 00:00 IST) are shown. An older problem that still exists is raised again as a fresh card.
- Each card shows when it was detected (and resolved or applied) and a one-line reason.
- **Approve** and **Dismiss** always write to the audit log.
- Rescan on demand: the "Rescan now" button, or `POST /api/suggestions/scan`.
- The feed lives only on the Suggestions page; it is not embedded in other pages.

**Rules for changing the loop**

1. A detector only reads. It never drafts, sends, or edits the sheet.
2. One-click auto-fix (`can_auto_fix=True`) only for an unambiguous, internal config fix. Anything that touches Gmail or needs judgement stays manual.
3. Each finding needs a stable fingerprint, so the same problem does not raise duplicate cards.
4. A detector that can confirm the fix calls `_auto_resolve(db, category, still_open, note)` with the fingerprints it still sees.
5. An executor that calls a reclassifier commits its own write in a separate `get_db()` block first; bulk loops commit per row.
6. Timestamps are stored in UTC and sent to the frontend as ISO strings ending in `Z`.

**Adding a detector**

1. Write `_detect_<name>(db)` in `app5/services/suggestion_service.py`, using `_upsert(...)` with a category, title, plain-language description, severity and fingerprint.
2. Call `_auto_resolve(...)` at the end if the fix can be confirmed by a later scan.
3. Register it in `run_suggestion_scan`.
4. Add a one-line reason for the new category to `REASON` in `web/src/components/SuggestionRow.tsx`.
5. Test locally with "Rescan now": the card appears; fix the condition; rescan; the card resolves.

---

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Nothing sent today, no error | Sheet unchanged, so the freshness gate skipped the run | Wait for the upstream sheet to update; the cycle rechecks hourly. Check `journalctl` for the freshness message. |
| Nothing sent, an exception in the logs | Sheet layout changed (a renamed header) or a fetch error | Find the header in `calling_sheet_service.py` patterns and widen the pattern. Never switch to fixed column positions. |
| `invalid_grant` / token expired | Gmail OAuth token revoked or expired | Re-authorise on a machine with a browser, copy `data/gmail_token.json` to the server, then restart `mira-backend`. The in-app connect button cannot work on the headless server. |
| Same mail sent many times | A rollback after mail left (the 4 Nov 2026 incident) | **Stop first:** turn the toggles off, and run `sudo systemctl stop mira-backend` if mail is still going out. Then read the logs, check guard markers, and count mail in the Sent folder. Report to the owner before restarting. |
| `UNIQUE constraint failed ... csp_code` | A CSP listed twice in the Calling Sheet | The duplicate is shown on the Suggestions page with the RM to contact. Get the sheet corrected. |
| `database is locked` | A long write transaction meeting the 1-minute pollers | Avoid long manual write transactions; commit per row in any script. |
| Recipient's card says "link no longer valid" right after a send | Their EmailLog row is not committed until the whole batch finishes | Ask them to retry after the batch completes. |
| Card links do not open at all | `PUBLIC_BASE_URL` does not match the externally reachable `/mira/` address | Verify with `curl` against the external IP, fix `.env`, restart. Mail already sent keeps its old links. |
| A level is skipped with "no template" | `default_template_id` went NULL after a template mapping edit | Re-link it; the Suggestions page can auto-fix this one. |
| Literal `{{...}}` text in a mail | A nested `{{#if}}` or a missing variable | Fix the template; compute combined flags in Python instead of nesting. |
| Permanent bounce | Wrong recipient address (for example `mgrfi.nashikrural@sbi.co.in`) | Get a corrected address from the business side; resending to the same address bounces again. |
| Sent mail disappears from the Sent folder | Something outside MIRA deletes it (filter or third-party app on the mailbox) | Not a MIRA bug; confirm via EmailLog and the audit log. |

---

## 8. Deploying a change to sending code

1. Change and test locally (there is no automated test suite: render and read samples, check for leftover `{{...}}`).
2. Commit without any AI co-author line, then push to **both** remotes:
   ```bash
   git push origin main && git push server-origin main
   ```
3. On the server, as root: `cd /home/prachi/MIRA_Email_Automation && git -c safe.directory=/home/prachi/MIRA_Email_Automation pull`, then `systemctl restart mira-backend`. A plain `git pull` fails with "dubious ownership" because the clone's files have mixed owners. Frontend-only changes need `npm run build` in `web/` and no restart.
4. Run the health check.
5. Remember: `app5/.env` and `app5/data/app.db` (templates, report config, send history) are not in git. Changes to them exist only on the server.

---

## 9. Reference

**Environment variables that affect sending** (names only):
`PUBLIC_BASE_URL`, `MAIL_SIGNATURE` (fixed sign-off used instead of the Gmail account's signature), `AUTOSEND_FETCH_TIME`, `AUTOSEND_SEND_TIME`, `AUTOSEND_RECHECK_MINUTES`, `EMAIL_BATCH_SIZE`, `EMAIL_PACE_MIN_SECONDS`, `EMAIL_PACE_MAX_SECONDS`, `DEFAULT_MAX_RETRIES`, `RETRY_BACKOFF_SECONDS`, `GMAIL_CREDENTIALS_PATH`, `GMAIL_TOKEN_PATH`, `GMAIL_USER_ID`, `GMAIL_ACCOUNT_ALIASES`, `CALLING_SHEET_SPREADSHEET_ID`, `CIRCLE_DASHBOARD_URL`, `DB_ENGINE`, `SQLITE_PATH`.

**Tables:** `report_masters`, `email_templates`, `distribution_jobs`, `email_logs`, `app_settings`, `weekly_report_snapshots`, `daily_loan_lead_snapshots`, `suggestions`, `audit_logs`.

**Status values:** job `Draft`, `In Progress`, `Completed`, `Completed With Errors`, `Failed`; email `Pending`, `Sent`, `Failed`, `Retrying`.

**API routes:**

| Route | Purpose |
| --- | --- |
| `GET /api/automation/status` | Daily autosend state and times |
| `PATCH /api/automation/autosend` | Daily + SBI Kiosk toggle |
| `PATCH /api/automation/skip-weekdays` | Days the Daily cycle skips |
| `POST /api/reports/send-by-frequency` | Manual draft or send |
| `PATCH /api/reports/delivery-mode` | Draft/send mode for reports |
| `GET /api/logs/delivery` | Delivery log |
| `GET /api/logs/audit` | Audit log |
| `GET /api/agent/stats/weekly?days=7` | Aggregate figures for Kiosk KAI and other agents (header `X-Agent-Token` with `STATS_API_TOKEN`, which opens only this route, or the full `AGENT_SERVICE_TOKEN`; 1–31 days): automatic and manual jobs, delivered / drafted / failed by frequency, level and day, open rate, toggles, sheet freshness, weekly baseline, open suggestions, reply-learning outcomes. Counts only, no names, addresses or mail text. |

**Pages:** Dashboard, Scheduler, Reports, Templates, Delivery Logs, Suggestions, Audit Logs, Settings.

---

## 10. When to stop and ask the owner

- Any send outside the normal schedule, including a late or repeated send
- Switching any cycle on or off
- Changing a report's `delivery_mode`, recipients or template mapping
- Anything that looks like duplicate mail, or mail sent with wrong numbers
- Any action on the server beyond the read-only health check
