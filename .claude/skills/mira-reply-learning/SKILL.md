---
name: mira-reply-learning
description: Operate, check and troubleshoot MIRA's self-improving reply-draft loop: acknowledgement drafts for incoming SBI mail are recorded, compared with the reply a person actually sent, and repeated edits are learned as rules that apply to the next drafts and switch themselves off if people keep undoing them. Use when asked how the learning loop works, what MIRA has learned, why a draft contains (or lost) a sentence, whether a rule should be switched off, why outcomes stay pending, or how to change the loop's thresholds. Not for report sending (see mira-email-sending).
---

# MIRA Reply-Draft Learning Loop

| | |
| --- | --- |
| Owner | Prachi Sundaram |
| System | MIRA, incoming-mail subsystem, connected Eko Gmail mailbox |
| Code | `app5/services/reply_learning_service.py` (the loop), `app5/services/incoming_ack_service.py` (drafting) |
| UI | Dashboard → Incoming → **"Reply Drafts — What Happened to Them"** panel, with **"What MIRA has learned"** inside it |
| Live instance | Rack server `122.176.147.78`, code at `/home/prachi/MIRA_Email_Automation` |
| Full technical reference | `CLAUDE.md` → "Incoming mail subsystem" |
| Related skill | `mira-email-sending` (report sending and the data-quality loop) |
| Last reviewed | 18 Dec 2026 |

MIRA drafts a short acknowledgement for routine incoming SBI mail. A person reviews each draft and sends it, edits it, writes something else, or ignores it. The loop watches what people did, learns the edits they keep making, applies them to the next drafts, and measures whether that helped. A rule that people keep undoing switches itself off.

```
1. RECORD    draft created  -> exact template text logged (signature kept apart)
2. MEASURE   reply sent     -> compared word by word -> outcome
3. LEARN     every 30 min   -> repeated edits become rules
4. APPLY     next draft     -> active rules added on top of the template
5. RE-MEASURE every 30 min  -> rule judged on drafts that carried it
6. SWITCH OFF               -> if people undo it, or drafts get worse
```

---

## 1. Rules that are never broken

1. **Drafts only.** This loop never sends mail. A person reviews and sends every draft. Never extend learning to anything that sends.
2. **No external model.** Mail text is never sent to an LLM or any outside service. All learning is local word comparison.
3. **Every rule is visible and can be switched off** from the panel. Switch-off is also automatic.
4. **A switched-off rule is never re-learned automatically.**
5. **Nothing specific to one email is learned.** Phrases with digits or `@` (ticket numbers, CSP codes, dates, contacts) are never learned. Phrases shorter than 3 words are never learned.
6. **The template text itself is never rewritten.** Rules sit on top of it at draft time.
7. **Recording must never break drafting.** `record_ack_draft` never raises: a failure there must not roll back `ack_draft_id` and cause a second draft.
8. **"Limit Approval Request" rows are excluded.** Their `ack_draft_id` holds a forwarded message id, not a draft.
9. Automatic rules were an **explicit owner decision on 5 Nov 2026**. Changing that (for example, requiring approval) needs the owner's say-so.

---

## 2. Prerequisites (server toggles)

| Toggle (`AppSetting` key) | Needed for | Default |
| --- | --- | --- |
| `incoming_sync_enabled` | Inbox ingest, Sent-folder scan, and the learning loop itself (it runs inside this poller) | Off |
| `incoming_ack_drafts_enabled` + `incoming_ack_drafts_since` | Creating acknowledgement drafts at all; `since` stops a first run sweeping the old backlog | Off |

With `incoming_sync_enabled` off, nothing is measured or learned. With drafting off, there is nothing new to learn from.

The loop runs from `scheduler_service.check_and_run_incoming_sync` (every minute) after the Sent scan: `refresh_reply_learning(get_signature)`. Outcomes are settled each run; learning and evaluation run at most every **30 minutes**.

---

## 3. How each step works

### 3.1 Record (`record_ack_draft`)

When `incoming_ack_service.create_ack_drafts` creates a draft, it logs a `ReplyDraftLog` row: the template's plain text, the signature text kept separately, the thread id, the template category, and the ids of any learned rules applied (`applied_rules_json`). Drafts made before recording existed are backfilled from the current template and marked `backfilled`.

### 3.2 Measure (`check_reply_draft_outcomes`)

After each Sent-folder scan, MIRA finds the first sent reply on the same thread and compares it with the draft **word by word**. The quoted history is stripped, and the signature is cut by its leading words. Line or sentence comparison was tried and gave false "edited" results, because plain-text Sent bodies hard-wrap mid-sentence and drop spaces.

| Outcome | Meaning |
| --- | --- |
| `sent_as_is` | Similarity ≥ 0.95 |
| `edited` | Between the two thresholds; added and removed phrases are stored |
| `replied_separately` | Similarity < 0.30: a different reply was written |
| `not_used` | No reply after 7 days **and** the incoming mail is not marked replied |
| `pending` | Not settled yet. The Sent scan covers recent mail only, so an old replied thread with no scanned reply stays pending |

### 3.3 Learn (`learn_reply_rules`)

Looks at `sent_as_is` and `edited` drafts from the last 90 days.

| Threshold | Value | Constant |
| --- | --- | --- |
| Sent replies a template needs before anything is learned | 5 | `LEARN_MIN_SENT` |
| Different emails the same change must appear in | 3 | `LEARN_MIN_SUPPORT` |
| Share of sent replies for an **always** rule | ≥ 60% | `LEARN_ALWAYS_RATE` |
| Conditional rule: change happens when the word is present | ≥ 80% | `COND_PRECISION` |
| Conditional rule: word is present when the change happens | ≥ 80% | `COND_RECALL` |
| Learning window | 90 days | `LEARN_WINDOW` |

A rule is an **add** (a phrase people keep adding) or a **remove** (a phrase people keep deleting). A **conditional** rule has a trigger word taken from the incoming mail's subject plus first 600 characters of body (words of 4+ letters, stopwords removed). Each new rule posts an `incoming_learned_rule` notice on the Suggestions page → Incoming tab.

### 3.4 Apply (`apply_learned_rules`)

At draft time, every active rule for that template whose condition matches is applied:
- **add:** the phrase goes in as its own paragraph before the closing paragraph, unless the draft already says it;
- **remove:** the phrase is taken out where it appears.

The applied rule ids are stored on the draft's log row.

### 3.5 Re-measure and switch off (`evaluate_learned_rules`)

After **5** sent drafts that carried a rule (`EVAL_MIN_DRAFTS`), the rule is switched off if:
- people undid it in **40% or more** of them (`SWITCH_OFF_UNDO_RATE`), or
- the template's as-is rate fell **more than 15 points** below its rate before the rule (`SWITCH_OFF_DROP`).

Switch-off sets `status = switched_off`, records the reason and `switched_off_by = auto-check`, and posts a notice on the Suggestions page → Incoming tab.

---

## 4. Where things live

| Piece | Location |
| --- | --- |
| Loop logic and thresholds | `app5/services/reply_learning_service.py` |
| Draft creation (calls record and apply) | `app5/services/incoming_ack_service.py` |
| Sent-folder scan | `app5/services/sent_mail_service.py` |
| Poller wiring | `app5/services/scheduler_service.py` → `check_and_run_incoming_sync` |
| Tables | `reply_draft_logs` (`ReplyDraftLog`), `learned_reply_rules` (`LearnedReplyRule`) in `app5/database/incoming_models.py` |
| Panel | `web/src/components/ReplyDraftLearning.tsx`, shown at the bottom of Dashboard → Incoming |
| Notices | Suggestions page → Incoming Mail tab, category `incoming_learned_rule` |
| Audit | `AuditLog` action `SWITCH_OFF_LEARNED_REPLY_RULE` |

**API routes** (all under `/api/incoming`):

| Route | Purpose |
| --- | --- |
| `GET /reply-drafts/summary` | Outcome counts per template |
| `GET /reply-drafts/detail` | Draft-by-draft list, filter by template and outcome |
| `GET /reply-rules` | All learned rules with status and reason |
| `POST /reply-rules/{id}/switch-off` | Switch a rule off by hand (audited) |

---

## 5. Standard operating procedures

### 5.1 Check the loop's health (read-only)

```bash
cd /home/prachi/MIRA_Email_Automation/app5 && venv/bin/python - <<'EOF' 2>&1 | grep -v -i warning
from sqlalchemy import func
from database.db import get_db
from database.models import AppSetting
from database.incoming_models import ReplyDraftLog, LearnedReplyRule
with get_db() as db:
    s = {r.key: r.value for r in db.query(AppSetting).all()}
    for k in ["incoming_sync_enabled", "incoming_ack_drafts_enabled", "incoming_ack_drafts_since"]:
        print(f"{k} = {s.get(k)}")
    print("--- Outcomes per template")
    for tpl, outcome, n in (db.query(ReplyDraftLog.template_category, ReplyDraftLog.outcome, func.count())
                            .group_by(ReplyDraftLog.template_category, ReplyDraftLog.outcome)
                            .order_by(ReplyDraftLog.template_category)):
        print(f"{tpl} | {outcome} | {n}")
    print("--- Learned rules")
    for r in db.query(LearnedReplyRule).order_by(LearnedReplyRule.id):
        cond = r.condition_keyword or "always"
        print(f"#{r.id} {r.status} | {r.template_category} | {r.action} '{r.phrase}' | when: {cond} | support {r.support}")
        if r.status == "switched_off":
            print(f"    off by {r.switched_off_by}: {r.switched_off_reason}")
EOF
```

Read it as:
- Toggles off → nothing new is drafted or learned; say so before anything else.
- Mostly `not_used` → people are not using the drafts. That is a template-quality signal, not a loop failure.
- Many `pending` → the Sent scan has not reached those threads yet, or sync is off.
- No rules → normal until a template has 5 sent replies with the same change in 3 emails.

### 5.2 Explain why a draft looks the way it does

1. Find the draft's row in the panel's detail list (or `GET /reply-drafts/detail`).
2. Its applied rule ids show which learned changes were added or removed.
3. Look those ids up in "What MIRA has learned" for the phrase, the condition and the reason.

### 5.3 Switch a rule off

Preferred: the **Switch off** button next to the rule in "What MIRA has learned". Or `POST /api/incoming/reply-rules/{id}/switch-off` as a logged-in user. Both write to the audit log. A switched-off rule is not learned again automatically.

Switch a rule off when it adds wording that is wrong for some senders, removes something required, or the owner asks. Do not delete rule rows: their history is the record of what was learned and why.

### 5.4 Change a threshold

Thresholds are constants at the top of the learning section in `reply_learning_service.py`. Changing one changes what future runs learn or switch off; existing rules are not re-judged against the old values. Get the owner's agreement, change it locally, check the effect with the health check on a copy of the data, then deploy (commit without any AI co-author line, push to both `origin` and `server-origin`, `git pull` on the server, `sudo systemctl restart mira-backend`).

---

## 6. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Panel shows "No reply drafts recorded yet" | Drafting is off, or the Sent folder has not been scanned | Check `incoming_ack_drafts_enabled` and `incoming_sync_enabled` |
| Everything stays `pending` | Sync off, or the replies are older than the Sent scan's window | Turn sync on (owner's decision); old threads may stay pending |
| A draft sent unchanged shows as `edited` | Signature or quoted text not stripped, for example a changed Gmail signature | Check the stored `signature_text` against the account's current signature |
| "Nothing learned yet" for weeks | Fewer than 5 sent replies per template, or edits differ each time | Expected; the loop needs repeated, identical edits |
| A learned rule adds the wrong sentence | It matched a common word, or the edit was specific to a few senders | Switch it off from the panel; consider a stricter threshold |
| A rule went off by itself | People undid it in 40%+ of drafts, or the as-is rate dropped 15+ points | Working as designed; the reason is shown on the rule |
| A rule should come back after being switched off | Switched-off rules are never re-learned automatically | Needs an owner decision and a manual change in the database |

---

## 7. When to stop and ask the owner

- Turning `incoming_sync_enabled` or `incoming_ack_drafts_enabled` on or off
- Changing any threshold, or switching rules to need approval instead of turning on automatically
- Bringing back a switched-off rule
- Any change that would make this loop send mail or send mail text outside the server
