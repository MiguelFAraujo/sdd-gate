"""CLI entrypoint for SDD Gate (Spec-Driven + 5-Block Always-On Engine)."""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .auditor import audit_repo, ensure_safe_gitignore, scan_roots, scaffold_repo
from .db import (
    DEFAULT_DB_PATH,
    cancel_session_timers,
    connect,
    enqueue_outbox,
    new_session_id,
    record_inbox_event,
    schedule_timer,
    utc_now_iso,
)
from .telegram_outbox import DEFAULT_ENV_PATH, flush_outbox, load_telegram_config
from .templates import QUESTIONS, format_telegram_questionnaire, render_spec_md, render_tasks_md


def parse_numbered_answers(raw_text: str) -> dict[str, str]:
    """Parse numbered Telegram replies ('1. ... 2. ...') or fallback to full text."""
    parsed: dict[str, str] = {}
    matches = list(re.finditer(r"(?m)^\s*([1-7])[).:\-]\s*(.+?)(?=^\s*[1-7][).:\-]|\Z)", raw_text, re.S))
    for m in matches:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(QUESTIONS):
            parsed[QUESTIONS[idx]["key"]] = m.group(2).strip()
    if not parsed and raw_text.strip():
        parsed["problem"] = raw_text.strip()
    return parsed


def _get_session(conn, session_id: str | None, repo_path: str | None = None):
    if session_id:
        row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise SystemExit(f"Sessão não encontrada: {session_id}")
        return row
    if repo_path:
        row = conn.execute(
            "SELECT * FROM sessions WHERE repo_path=? ORDER BY updated_at DESC LIMIT 1",
            (str(Path(repo_path).resolve()),),
        ).fetchone()
        if row:
            return row
    row = conn.execute(
        "SELECT * FROM sessions WHERE status IN ('PENDING_ANSWERS', 'SPEC_DRAFTED') ORDER BY updated_at DESC LIMIT 1"
    ).fetchone()
    if not row:
        raise SystemExit("Nenhuma sessão SDD ativa encontrada.")
    return row



def _trigger_gobot_sdd(name: str, repo: str, kind: str) -> bool:
    import urllib.request
    tok_file = Path("/mnt/storage/lab/change-guard/.rollback_token")
    if not tok_file.exists():
        return False
    tok = tok_file.read_text(encoding="utf-8").strip()
    data = json.dumps({"name": name, "repo": repo, "kind": kind}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:8085/api/sdd/start",
        data=data,
        headers={"Content-Type": "application/json", "X-Rollback-Token": tok},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False

def cmd_start(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    try:
        repo.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    session_id = new_session_id()
    now = utc_now_iso()
    _, chat_id = load_telegram_config(Path(args.env_file))

    with connect(Path(args.db)) as conn:
        conn.execute(
            """
            INSERT INTO sessions (id, project_name, repo_path, kind, status, current_step, answers_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'PENDING_ANSWERS', 1, '{}', ?, ?)
            """,
            (session_id, args.name, str(repo), args.kind, now, now),
        )
        record_inbox_event(
            conn,
            "QUESTIONNAIRE_STARTED",
            {"project_name": args.name, "repo_path": str(repo), "kind": args.kind},
            session_id=session_id,
            idempotency_key=f"start:{session_id}",
        )
        schedule_timer(conn, session_id, "REMIND_UNANSWERED", delay_hours=6.0)
        msg = format_telegram_questionnaire(session_id, args.name, str(repo), args.kind)
        outbox_id = enqueue_outbox(conn, chat_id, msg, idempotency_key=f"q:{session_id}")
        gobot_sent = False if args.no_send else _trigger_gobot_sdd(args.name, str(repo), args.kind)
        if gobot_sent:
            if outbox_id is not None:
                conn.execute(
                    "UPDATE outbox_messages SET status='sent', attempts=attempts+1, sent_at=? WHERE id=?",
                    (utc_now_iso(), outbox_id),
                )
            flush_stats = {"queued": 1, "sent": 1, "via": "gobot"}
        else:
            flush_stats = flush_outbox(conn, Path(args.env_file)) if not args.no_send else {"queued": 1, "sent": 0}

    print(json.dumps({"session_id": session_id, "status": "PENDING_ANSWERS", "outbox": flush_stats}, ensure_ascii=False))
    return 0


def cmd_answer(args: argparse.Namespace) -> int:
    with connect(Path(args.db)) as conn:
        row = _get_session(conn, args.id, args.repo)
        answers: dict[str, Any] = json.loads(row["answers_json"] or "{}")

        if args.answers_json:
            incoming = json.loads(args.answers_json)
            if not isinstance(incoming, dict):
                raise SystemExit("--answers-json deve ser um objeto JSON.")
            answers.update({str(k): str(v) for k, v in incoming.items()})
        elif args.step is not None:
            idx = args.step - 1
            if not (0 <= idx < len(QUESTIONS)):
                raise SystemExit("--step deve estar entre 1 e 7.")
            answers[QUESTIONS[idx]["key"]] = args.text.strip()
        elif args.text:
            answers.update(parse_numbered_answers(args.text))
        else:
            raise SystemExit("Informe --answers-json, --step/--text ou --text.")

        answered_count = sum(1 for q in QUESTIONS if str(answers.get(q["key"], "")).strip())
        next_step = min(len(QUESTIONS), answered_count + 1)
        new_status = "SPEC_DRAFTED" if answered_count >= len(QUESTIONS) else "PENDING_ANSWERS"

        conn.execute(
            "UPDATE sessions SET answers_json=?, current_step=?, status=?, updated_at=? WHERE id=?",
            (json.dumps(answers, ensure_ascii=False), next_step, new_status, utc_now_iso(), row["id"]),
        )
        record_inbox_event(
            conn,
            "ANSWER_RECORDED",
            {"answered": answered_count, "total": len(QUESTIONS)},
            session_id=row["id"],
        )

        if args.auto_approve and answered_count >= len(QUESTIONS):
            _approve_session(conn, row["id"], answers, row["project_name"], Path(row["repo_path"]), row["kind"], Path(args.env_file), not args.no_send)
            new_status = "APPROVED"

    print(json.dumps({"session_id": row["id"], "answered": answered_count, "total": len(QUESTIONS), "status": new_status}, ensure_ascii=False))
    return 0


def _approve_session(
    conn,
    session_id: str,
    answers: dict[str, Any],
    project_name: str,
    repo: Path,
    kind: str,
    env_file: Path,
    send_telegram: bool,
) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    ensure_safe_gitignore(repo)
    (repo / "SPEC.md").write_text(
        render_spec_md(project_name, str(repo), kind, answers, status="APPROVED", session_id=session_id),
        encoding="utf-8",
    )
    if not (repo / "TASKS.md").exists():
        (repo / "TASKS.md").write_text(render_tasks_md(project_name, is_retrofit=False), encoding="utf-8")

    now = utc_now_iso()
    conn.execute(
        "UPDATE sessions SET status='APPROVED', approved_at=?, updated_at=? WHERE id=?",
        (now, now, session_id),
    )
    cancel_session_timers(conn, session_id)
    record_inbox_event(conn, "SPEC_APPROVED", {"repo": str(repo)}, session_id=session_id, idempotency_key=f"approve:{session_id}")
    _, chat_id = load_telegram_config(env_file)
    enqueue_outbox(
        conn,
        chat_id,
        f"✅ SDD APROVADO [{session_id}]\nProjeto: {project_name}\nSPEC.md e TASKS.md gerados em {repo}\nImplementação liberada.",
        idempotency_key=f"approved_msg:{session_id}",
    )
    if send_telegram:
        flush_outbox(conn, env_file)


def cmd_approve(args: argparse.Namespace) -> int:
    with connect(Path(args.db)) as conn:
        row = _get_session(conn, args.id, args.repo)
        answers = json.loads(row["answers_json"] or "{}")
        _approve_session(
            conn,
            row["id"],
            answers,
            row["project_name"],
            Path(row["repo_path"]),
            row["kind"],
            Path(args.env_file),
            not args.no_send,
        )
    print(json.dumps({"session_id": row["id"], "status": "APPROVED"}, ensure_ascii=False))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    res = audit_repo(repo)
    db_approved = False
    with connect(Path(args.db)) as conn:
        row = conn.execute(
            "SELECT id, status FROM sessions WHERE repo_path=? ORDER BY updated_at DESC LIMIT 1",
            (str(repo),),
        ).fetchone()
        if row and row["status"] == "APPROVED":
            db_approved = True

    ok = res.has_spec and (res.spec_approved or db_approved) and res.has_tasks and res.has_safe_gitignore
    payload = {
        "gate": "OPEN" if ok else "BLOCKED",
        "repo": str(repo),
        "has_spec": res.has_spec,
        "spec_approved": res.spec_approved or db_approved,
        "has_tasks": res.has_tasks,
        "has_safe_gitignore": res.has_safe_gitignore,
        "issues": res.issues,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def cmd_scaffold(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    changed = scaffold_repo(repo, name=args.name, approve=args.approve)
    print(json.dumps({"repo": str(repo), "changed": changed}, ensure_ascii=False))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    roots = [Path(r) for r in args.roots]
    host = socket.gethostname()
    results = scan_roots(roots)
    with connect(Path(args.db)) as conn:
        now = utc_now_iso()
        for r in results:
            sdd_status = "APPROVED" if (r["has_spec"] and r["spec_approved"] and r["has_tasks"] and r["has_safe_gitignore"]) else "NEEDS_RETROFIT"
            conn.execute(
                """
                INSERT INTO project_registry (repo_path, project_name, host, github_url, has_spec, has_tasks, has_gitignore, sdd_status, last_audited_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo_path) DO UPDATE SET
                    project_name=excluded.project_name,
                    host=excluded.host,
                    github_url=excluded.github_url,
                    has_spec=excluded.has_spec,
                    has_tasks=excluded.has_tasks,
                    has_gitignore=excluded.has_gitignore,
                    sdd_status=excluded.sdd_status,
                    last_audited_at=excluded.last_audited_at
                """,
                (r["path"], r["name"], host, r["remote_url"], int(r["has_spec"]), int(r["has_tasks"]), int(r["has_safe_gitignore"]), sdd_status, now),
            )
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            issues = ", ".join(r["issues"]) if r["issues"] else "OK"
            print(f"{r['name']:32s} | git:{int(r['has_git'])} gh:{int(r['is_github'])} spec:{int(r['has_spec'])} gi:{int(r['has_safe_gitignore'])} | {issues}")
    return 0


def cmd_tick(args: argparse.Namespace) -> int:
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    local_hour = datetime.now().hour
    quiet = local_hour >= 22 or local_hour < 7
    _, chat_id = load_telegram_config(Path(args.env_file))
    reminders = 0

    with connect(Path(args.db)) as conn:
        if not quiet:
            due = conn.execute(
                """
                SELECT t.id, t.session_id, s.project_name, s.status
                FROM timers t
                JOIN sessions s ON s.id = t.session_id
                WHERE t.status='scheduled' AND t.fire_at <= ?
                """,
                (now_iso,),
            ).fetchall()
            for item in due:
                if item["status"] == "PENDING_ANSWERS":
                    enqueue_outbox(
                        conn,
                        chat_id,
                        f"⏰ Lembrete SDD [{item['session_id']}]: projeto `{item['project_name']}` aguardando respostas do questionário para liberar código.",
                        idempotency_key=f"remind:{item['id']}",
                    )
                    reminders += 1
                conn.execute("UPDATE timers SET status='fired', fired_at=? WHERE id=?", (now_iso, item["id"]))
        flush_stats = flush_outbox(conn, Path(args.env_file)) if not args.no_send else {"queued": 0, "sent": 0}

    print(json.dumps({"quiet_hours": quiet, "reminders_queued": reminders, "outbox": flush_stats}, ensure_ascii=False))
    return 0


def cmd_notify(args: argparse.Namespace) -> int:
    _, chat_id = load_telegram_config(Path(args.env_file))
    with connect(Path(args.db)) as conn:
        enqueue_outbox(conn, chat_id, args.message)
        stats = flush_outbox(conn, Path(args.env_file)) if not args.no_send else {"queued": 1, "sent": 0}
    print(json.dumps({"outbox": stats}, ensure_ascii=False))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    with connect(Path(args.db)) as conn:
        rows = conn.execute(
            "SELECT id, project_name, kind, status, current_step, repo_path, updated_at FROM sessions ORDER BY updated_at DESC LIMIT 25"
        ).fetchall()
    print(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sdd-gate", description="SDD + Always-On Telegram Gate")
    p.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite DB path")
    p.add_argument("--env-file", default=str(DEFAULT_ENV_PATH), help="Env file with TELEGRAM_BOT_TOKEN")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_start = sub.add_parser("start", help="Start SDD questionnaire and notify Telegram")
    s_start.add_argument("--name", required=True)
    s_start.add_argument("--repo", required=True)
    s_start.add_argument("--kind", default="app", choices=["app", "agent", "cli", "site", "service"])
    s_start.add_argument("--no-send", action="store_true")
    s_start.set_defaults(func=cmd_start)

    s_ans = sub.add_parser("answer", help="Record questionnaire answers")
    s_ans.add_argument("--id", help="Session ID (defaults to latest active)")
    s_ans.add_argument("--repo", help="Match latest session by repo path")
    s_ans.add_argument("--step", type=int, help="Question index 1..7")
    s_ans.add_argument("--text", help="Answer text (single or numbered 1..7)")
    s_ans.add_argument("--answers-json", help="JSON dict mapping keys to answers")
    s_ans.add_argument("--auto-approve", action="store_true")
    s_ans.add_argument("--no-send", action="store_true")
    s_ans.set_defaults(func=cmd_answer)

    s_app = sub.add_parser("approve", help="Approve session and render SPEC.md + TASKS.md")
    s_app.add_argument("--id")
    s_app.add_argument("--repo")
    s_app.add_argument("--no-send", action="store_true")
    s_app.set_defaults(func=cmd_approve)

    s_chk = sub.add_parser("check", help="Gate check before writing code")
    s_chk.add_argument("--repo", required=True)
    s_chk.set_defaults(func=cmd_check)

    s_scf = sub.add_parser("scaffold", help="Retrofit missing .gitignore, SPEC.md, TASKS.md")
    s_scf.add_argument("--repo", required=True)
    s_scf.add_argument("--name")
    s_scf.add_argument("--approve", action="store_true")
    s_scf.set_defaults(func=cmd_scaffold)

    s_aud = sub.add_parser("audit", help="Audit projects under root folders")
    s_aud.add_argument("--roots", nargs="+", required=True)
    s_aud.add_argument("--json", action="store_true")
    s_aud.set_defaults(func=cmd_audit)

    s_tck = sub.add_parser("tick", help="Process Always-On timers and flush Telegram outbox")
    s_tck.add_argument("--no-send", action="store_true")
    s_tck.set_defaults(func=cmd_tick)

    s_ntf = sub.add_parser("notify", help="Send a direct Telegram outbox notification")
    s_ntf.add_argument("--message", required=True)
    s_ntf.add_argument("--no-send", action="store_true")
    s_ntf.set_defaults(func=cmd_notify)

    s_lst = sub.add_parser("list", help="List recent SDD sessions")
    s_lst.set_defaults(func=cmd_list)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
