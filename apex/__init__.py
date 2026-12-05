import hmac
import os
import re
import secrets
import sqlite3
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask, abort, jsonify, redirect, render_template, request, url_for

from .events import InvalidEvent, parse_event, parse_usd
from .ledger import CallConflict, ChainBroken, Ledger
from .reporting import chart_ceiling, forecast, signed_usd, summarize, usd
from .review import build_review
from .review_export import make_bundle, parse_review_end

PERIODS = (7, 30, 90)


def _secret(name: str) -> str:
    value = os.environ.get(name, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value):
        raise RuntimeError(f"Set {name} to a 32–128 character URL-safe secret.")
    return value


def configured_ledger() -> Ledger:
    path = Path(os.environ.get("APEX_DB_PATH", "data/calls.sqlite3"))
    return Ledger(path, _secret("APEX_SIGNING_KEY").encode("ascii"))


def _matches(received: str | None, expected: str) -> bool:
    return hmac.compare_digest((received or "").encode("utf-8"), expected.encode("ascii"))


def create_app(*, demo: bool = False) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 8192
    if demo:
        from .demo import seed_demo

        directory = TemporaryDirectory(prefix="apex-demo-")
        app.extensions["demo_dir"] = directory
        ledger = Ledger(Path(directory.name) / "calls.sqlite3", secrets.token_bytes(32))
        ledger.initialize()
        seed_demo(ledger)
        ingest_token = dashboard_token = ""
    else:
        ledger = configured_ledger()
        ingest_token = _secret("APEX_INGEST_TOKEN")
        dashboard_token = _secret("APEX_DASHBOARD_TOKEN")
        if len({ingest_token, dashboard_token, ledger.signing_key.decode("ascii")}) != 3:
            raise RuntimeError("Use different values for the signing key and both access tokens.")
    csrf = hmac.digest(ledger.signing_key, b"apex-budget-form-v1", "sha256").hex()
    app.jinja_env.filters.update(usd=usd, signed_usd=signed_usd, count=lambda value: f"{value:,}")
    app.jinja_env.globals.update(demo=demo)

    @app.before_request
    def authorize():
        authorization = request.authorization
        if request.endpoint == "record_call":
            if demo:
                return jsonify(error="This sample ledger is read-only."), 403
            if (
                authorization is None
                or authorization.type != "bearer"
                or not _matches(authorization.token, ingest_token)
            ):
                return jsonify(error="A valid ingest token is required."), 401, {
                    "WWW-Authenticate": "Bearer"
                }
        elif not demo and request.endpoint != "static":
            if (
                authorization is None
                or authorization.type != "basic"
                or authorization.username != "operator"
                or not _matches(authorization.password, dashboard_token)
            ):
                return "Operator credentials required.", 401, {
                    "WWW-Authenticate": 'Basic realm="ApexOrchestrator", charset="UTF-8"'
                }

    @app.after_request
    def response_headers(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        policy = "default-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'self'; base-uri 'none'"
        response.headers["Content-Security-Policy"] = policy if demo else f"{policy}; frame-ancestors 'none'"
        return response

    @app.post("/api/v1/calls")
    def record_call():
        if not request.is_json:
            return jsonify(error="Send the call as application/json."), 415
        try:
            event = parse_event(request.get_json(silent=True))
            entry, ledger_id, duplicate = ledger.append(event)
        except InvalidEvent as exc:
            return jsonify(error=str(exc)), 400
        except CallConflict as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(
            call_id=entry.event["call_id"],
            ledger_id=ledger_id,
            sequence=entry.sequence,
            recorded_at=entry.recorded_at,
            previous_hash=entry.previous_hash,
            hash=entry.hash,
            receipt_path=url_for("call_detail", sequence=entry.sequence),
            duplicate=duplicate,
        ), 200 if duplicate else 201

    @app.get("/")
    def overview():
        snapshot = ledger.snapshot()
        days = request.args.get("days", default=7, type=int)
        days = days if days in PERIODS else 7
        today = datetime.now(UTC).date()
        report = summarize(snapshot.entries, today, days)
        projection = forecast(snapshot.entries, today)
        chart_top = chart_ceiling(max(spend.nanos for spend in report.daily.values()))
        last = next(reversed(report.daily))
        selected_day = next(
            (day for day in reversed(report.daily) if report.daily[day].calls), last
        )
        return render_template(
            "overview.html",
            head=snapshot.head,
            report=report,
            projection=projection,
            budget=snapshot.budget_nanos,
            days=days,
            periods=PERIODS,
            first=today - timedelta(days=days - 1),
            last=today,
            chart_top=chart_top,
            ticks=[chart_top * count // 4 for count in range(4, -1, -1)],
            selected_day=selected_day,
            label_step={7: 1, 30: 5, 90: 15}[days],
        )

    def review_dates():
        today = datetime.now(UTC).date()
        latest = today - timedelta(days=1)
        end = parse_review_end(request.args.get("end", latest.isoformat()), today=today)
        return today, latest, end

    @app.get("/review")
    def weekly_review():
        try:
            today, latest, end = review_dates()
        except ValueError as exc:
            abort(400, description=str(exc))
        snapshot = ledger.snapshot()
        week = timedelta(days=7)
        return render_template(
            "review.html", report=build_review(snapshot.entries, end), head=snapshot.head,
            today=today, latest_end=latest, end=end,
            previous_week=end - week if end >= date.min + timedelta(days=20) else None,
            next_week=min(end + week, latest) if end < latest else None,
        )

    @app.get("/api/v1/review")
    def review_export():
        try:
            _, _, end = review_dates()
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        sequence = request.args.get("sequence")
        signature = request.args.get("at")
        if sequence is not None and not re.fullmatch(r"0|[1-9][0-9]{0,18}", sequence):
            return jsonify(error="Use a nonnegative ledger sequence."), 400
        if signature is not None and (sequence is None or not re.fullmatch(r"[0-9a-f]{64}", signature)):
            return jsonify(error="A pinned export requires a sequence and checkpoint signature."), 400
        try:
            snapshot = ledger.snapshot(through=int(sequence) if sequence is not None else None)
        except IndexError:
            return jsonify(error="This checkpoint is unavailable. Reopen the weekly review."), 409
        if signature is not None and not _matches(signature, snapshot.head.signature):
            return jsonify(error="The ledger has changed. Reopen the weekly review."), 409
        response = jsonify(make_bundle(snapshot, end, ledger.signing_key))
        filename = f"apex-review-{end.isoformat()}-{snapshot.head.sequence}.json"
        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @app.get("/ledger")
    def call_log():
        snapshot = ledger.snapshot()
        before = request.args.get("before", snapshot.head.sequence + 1, type=int)
        end = max(0, min(before - 1, snapshot.head.sequence))
        entries = list(reversed(snapshot.entries[max(0, end - 25):end]))
        older = entries[-1].sequence if entries and entries[-1].sequence > 1 else None
        return render_template(
            "ledger.html", head=snapshot.head, entries=entries, older=older,
            paginated=end < snapshot.head.sequence,
        )

    @app.get("/ledger/<int:sequence>")
    def call_detail(sequence: int):
        snapshot = ledger.snapshot()
        if not 1 <= sequence <= snapshot.head.sequence:
            abort(404)
        return render_template(
            "call.html", head=snapshot.head, entry=snapshot.entries[sequence - 1]
        )

    @app.get("/api/v1/checkpoint")
    def checkpoint():
        response = jsonify(asdict(ledger.snapshot().head))
        response.headers["Content-Disposition"] = 'attachment; filename="apex-checkpoint.json"'
        return response

    @app.route("/budget", methods=["GET", "POST"])
    def budget_page():
        snapshot = ledger.snapshot()
        error = None
        if request.method == "POST":
            if demo or not _matches(request.form.get("csrf"), csrf):
                abort(403)
            amount = request.form.get("limit", "").strip()
            try:
                limit = parse_usd(amount) if amount else None
                if limit == 0:
                    raise ValueError("Enter a positive budget or leave the field blank to clear it.")
            except ValueError as exc:
                error = str(exc)
            else:
                ledger.set_budget(limit)
                return redirect(url_for("budget_page", saved=1), code=303)

        projection = forecast(snapshot.entries, datetime.now(UTC).date())
        return render_template(
            "budget.html", head=snapshot.head, projection=projection, limit=snapshot.budget_nanos,
            csrf=csrf, error=error, saved=request.args.get("saved") == "1",
        ), 400 if error else 200

    @app.get("/setup")
    def setup():
        return render_template("setup.html")

    def ledger_problem(title: str, detail: str, code: str):
        if request.path.startswith("/api/"):
            return jsonify(error=detail, code=code), 503
        return render_template("problem.html", title=title, detail=detail, broken=code == "chain_broken"), 503

    @app.errorhandler(ChainBroken)
    def chain_broken(exc):
        return ledger_problem("Chain broken", str(exc), "chain_broken")

    @app.errorhandler(sqlite3.DatabaseError)
    def storage_problem(exc):
        app.logger.error("Ledger storage failure. %s", exc)
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        if code in (sqlite3.SQLITE_ERROR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return ledger_problem(
                "Chain broken", "The ledger database could not be read or verified.", "chain_broken"
            )
        return ledger_problem(
            "Ledger unavailable",
            "Check that the initialized database is present and accessible, then try again.",
            "ledger_unavailable",
        )

    @app.errorhandler(413)
    def too_large(_exc):
        return jsonify(error="The request body exceeds 8 KB."), 413

    return app
