"""
Aggregate sending figures for other systems (Kiosk KAI) to read.

Counts only: no recipient names, email addresses, mail text or tokens ever
leave through here. Read-only — it never fetches the Calling Sheet, never
touches Gmail and never writes to the database.

Timestamps in the DB are naive UTC (datetime.utcnow()); the server runs on
IST, so day buckets use the server's local date, the same day the autosend
cycles use.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import func

from config import settings
from database.models import AppSetting, DistributionJob, EmailLog, EmailStatus, ReportMaster, ReportUpload
from database.snapshot_models import WeeklyReportSnapshot
from utils.helpers import utc_iso

MAX_DAYS = 31

# sent_via values written by email_service.run_distribution_job
_DELIVERED = "gmail"
_DRAFTED = "gmail_draft"

# The Daily, SBI Kiosk and Weekly autosend cycles create their jobs as this
# system user (autosend_service._SYSTEM_USER / weekly_autosend_service) with
# is_scheduled_run=False; is_scheduled_run marks only the saved-schedule and
# auto-distribution pollers. A job is automatic if either is true.
_AUTOSEND_USER_ID = 2


def _local_offset() -> timedelta:
    """Server local time minus UTC, rounded to the minute (IST: +5:30)."""
    diff = datetime.now() - datetime.utcnow()
    return timedelta(minutes=round(diff.total_seconds() / 60))


def _pct(part: int, whole: int) -> float | None:
    return round(100.0 * part / whole, 1) if whole else None


def weekly_stats(db, days: int = 7) -> dict:
    days = max(1, min(int(days), MAX_DAYS))
    now_utc = datetime.utcnow()
    since_utc = now_utc - timedelta(days=days)
    offset = _local_offset()

    from services import send_guard
    from services.automation_settings_service import (
        get_autosend_enabled,
        get_autosend_skip_weekdays,
        get_incoming_ack_enabled,
        get_incoming_sync_enabled,
        get_limit_forward_enabled,
        get_weekly_autosend_enabled,
    )
    from services.calling_sheet_freshness_service import is_confirmed_fresh_today

    settings_rows = {r.key: r.value for r in db.query(AppSetting).all()}

    # ---- Sending: one row per email in the window, joined to its report's frequency
    rows = (
        db.query(
            EmailLog.status, EmailLog.sent_via, EmailLog.recipient_type,
            EmailLog.open_count, EmailLog.detail_open_count,
            DistributionJob.id, DistributionJob.created_at, DistributionJob.is_scheduled_run,
            DistributionJob.created_by,
            ReportMaster.frequency,
        )
        .join(DistributionJob, DistributionJob.id == EmailLog.job_id)
        .join(ReportUpload, ReportUpload.id == DistributionJob.upload_id)
        .join(ReportMaster, ReportMaster.id == ReportUpload.report_master_id)
        .filter(DistributionJob.created_at >= since_utc)
        .all()
    )

    def _bucket() -> dict:
        return {"emails": 0, "delivered": 0, "drafted": 0, "failed": 0, "pending": 0}

    totals = _bucket()
    by_frequency: dict[str, dict] = defaultdict(_bucket)
    by_level: dict[str, dict] = defaultdict(_bucket)
    by_day: dict[str, dict] = defaultdict(_bucket)
    jobs, automatic_jobs = set(), set()
    opened = detail_opened = 0

    for (status, sent_via, level, open_count, detail_count, job_id, created_at, scheduled,
         created_by, frequency) in rows:
        day = (created_at + offset).date().isoformat()
        if status == EmailStatus.SENT and sent_via == _DELIVERED:
            key = "delivered"
            opened += 1 if (open_count or 0) > 0 else 0
            detail_opened += 1 if (detail_count or 0) > 0 else 0
        elif status == EmailStatus.SENT and sent_via == _DRAFTED:
            key = "drafted"
        elif status == EmailStatus.FAILED:
            key = "failed"
        else:
            key = "pending"  # Pending / Retrying
        for bucket in (totals, by_frequency[frequency or "Unknown"], by_level[level or "Unknown"], by_day[day]):
            bucket["emails"] += 1
            bucket[key] += 1
        jobs.add(job_id)
        if scheduled or created_by == _AUTOSEND_USER_ID:
            automatic_jobs.add(job_id)

    # ---- Weekly cycle and its growth baseline
    latest_snapshot = (
        db.query(WeeklyReportSnapshot.report_date, func.count())
        .group_by(WeeklyReportSnapshot.report_date)
        .order_by(WeeklyReportSnapshot.report_date.desc())
        .first()
    )

    return {
        "service": "mira",
        "as_of": utc_iso(now_utc),
        "window": {"days": days, "from": utc_iso(since_utc), "to": utc_iso(now_utc)},
        "automation": {
            "daily_autosend": get_autosend_enabled(db),
            "weekly_autosend": get_weekly_autosend_enabled(db),
            "incoming_sync": get_incoming_sync_enabled(db),
            "incoming_ack_drafts": get_incoming_ack_enabled(db),
            "limit_forward": get_limit_forward_enabled(db),
            "skip_weekdays": get_autosend_skip_weekdays(db),
            "fetch_time": settings.autosend_fetch_time,
            "send_time": settings.autosend_send_time,
        },
        "calling_sheet": {
            "confirmed_fresh_today": is_confirmed_fresh_today(db),
            "last_confirmed_fresh_date": settings_rows.get("autosend_baseline_date"),
        },
        "sending": {
            "jobs": len(jobs),
            "automatic_jobs": len(automatic_jobs),
            "manual_jobs": len(jobs) - len(automatic_jobs),
            "totals": totals,
            "by_frequency": dict(by_frequency),
            "by_level": dict(by_level),
            "by_day": dict(sorted(by_day.items())),
            "duplicate_guard_reports_today": sorted(send_guard.autosend_reports_started_today()),
        },
        "engagement": {
            "delivered": totals["delivered"],
            "opened": opened,
            "open_rate_pct": _pct(opened, totals["delivered"]),
            "detail_page_opened": detail_opened,
            "detail_open_rate_pct": _pct(detail_opened, totals["delivered"]),
            "note": "Opens need the tracking pixel to load; many mail clients block it, so this is a lower bound.",
        },
        "weekly": {
            "last_sent_monday": settings_rows.get("weekly_autosend_last_sent_monday"),
            "last_baseline_captured_monday": settings_rows.get("weekly_baseline_last_captured_monday"),
            "latest_snapshot_date": latest_snapshot[0].isoformat() if latest_snapshot else None,
            "latest_snapshot_rows": latest_snapshot[1] if latest_snapshot else 0,
        },
        "suggestions": _suggestion_stats(db, since_utc),
        "reply_learning": _reply_learning_stats(db),
    }


def _suggestion_stats(db, since_utc: datetime) -> dict:
    from database.suggestion_models import Suggestion
    from services.suggestion_service import FEED_START_UTC

    open_rows = (
        db.query(Suggestion.category, Suggestion.severity, func.count())
        .filter(Suggestion.status == "pending", Suggestion.detected_at >= FEED_START_UTC)
        .group_by(Suggestion.category, Suggestion.severity)
        .all()
    )
    open_by_category: dict[str, dict] = {}
    for category, severity, n in open_rows:
        open_by_category.setdefault(category, {})[severity] = n
    resolved = (
        db.query(func.count(Suggestion.id))
        .filter(Suggestion.status == "resolved", Suggestion.resolved_at >= since_utc)
        .scalar()
    )
    return {
        "open": sum(n for _, _, n in open_rows),
        "open_by_category": open_by_category,
        "auto_resolved_in_window": resolved or 0,
    }


def _reply_learning_stats(db) -> dict:
    from database.incoming_models import LearnedReplyRule, ReplyDraftLog

    outcomes = dict(
        db.query(ReplyDraftLog.outcome, func.count()).group_by(ReplyDraftLog.outcome).all()
    )
    rules = dict(
        db.query(LearnedReplyRule.status, func.count()).group_by(LearnedReplyRule.status).all()
    )
    decided = outcomes.get("sent_as_is", 0) + outcomes.get("edited", 0)
    return {
        "draft_outcomes": outcomes,
        "sent_as_is_rate_pct": _pct(outcomes.get("sent_as_is", 0), decided),
        "rules_active": rules.get("active", 0),
        "rules_switched_off": rules.get("switched_off", 0),
    }
