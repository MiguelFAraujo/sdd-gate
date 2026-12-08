"""SDD Questionnaire definitions and SPEC.md / TASKS.md / .gitignore templates."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

TZ_BRT = timezone(timedelta(hours=-3))
from typing import Any

QUESTIONS: list[dict[str, str]] = [
    {
        "key": "problem",
        "title": "Problema & Objetivo",
        "prompt": "Qual dor real esse projeto resolve e qual é o objetivo em 1 frase?",
    },
    {
        "key": "audience",
        "title": "Público & Onde Roda",
        "prompt": "Quem vai usar e onde roda (Kali, IDT-Lab, Docker, Web, Android, Telegram)?",
    },
    {
        "key": "scope",
        "title": "Escopo MVP (Entra vs Não Entra)",
        "prompt": "Quais as 3 entregas essenciais do MVP e o que fica explicitamente FORA agora?",
    },
    {
        "key": "stack",
        "title": "Stack, Infra & GitHub",
        "prompt": "Qual linguagem/framework, porta/serviço e o repo GitHub será público ou privado?",
    },
    {
        "key": "security",
        "title": "Segurança & Dados",
        "prompt": "Quais segredos (.env), bancos/SQLite, limites de rede/auth e dados sensíveis existem?",
    },
    {
        "key": "acceptance",
        "title": "Critérios de Aceite",
        "prompt": "Como validar e testar que está 100% pronto (pytest/unittest, lint, HTTP, E2E)?",
    },
    {
        "key": "always_on",
        "title": "Arquitetura Always-On (5 Blocos)",
        "prompt": "Se for agente/serviço contínuo: como funcionam Inbox, Timers, Memória, Permissões e Outbox? (ou 'N/A')",
    },
]

SAFE_GITIGNORE_LINES = [
    "# SDD Gate Security Defaults",
    ".env",
    ".env.*",
    "!.env.example",
    "*.pem",
    "*.key",
    "*.p12",
    "id_ed25519*",
    "id_rsa*",
    "*.db",
    "*.db-shm",
    "*.db-wal",
    "*.sqlite",
    "*.sqlite3",
    "*.log",
    "__pycache__/",
    "*.py[cod]",
    ".venv/",
    "venv/",
    ".pytest_cache/",
    "node_modules/",
]


def format_telegram_questionnaire(session_id: str, project_name: str, repo_path: str, kind: str) -> str:
    """Format the 7-question SDD interview for Telegram mobile readability."""
    lines = [
        f"📋 QUESTIONÁRIO SDD [{session_id}]",
        f"Projeto: {project_name} ({kind})",
        f"Repo: {repo_path}",
        "",
        "Responda aqui no chat (ex: `1. ... 2. ...` ou em texto livre) para liberar a criação/edição de código:",
        "",
    ]
    for idx, q in enumerate(QUESTIONS, start=1):
        lines.append(f"{idx}. {q['title']}: {q['prompt']}")
    lines.extend(
        [
            "",
            f"Comandos rápidos: `/spec {session_id} ...` ou responda direto mencionando `{session_id}`.",
        ]
    )
    return "\n".join(lines)


def render_spec_md(
    project_name: str,
    repo_path: str,
    kind: str,
    answers: dict[str, Any],
    status: str = "APPROVED",
    session_id: str = "",
) -> str:
    """Render SPEC.md from questionnaire answers or retrofit metadata."""
    now = datetime.now(TZ_BRT).strftime("%d/%m/%Y %H:%M BRT")
    lines = [
        f"# SPEC — {project_name}",
        "",
        f"- **Status:** `{status}`",
        f"- **Tipo:** `{kind}`",
        f"- **Repositório Local:** `{repo_path}`",
        f"- **Sessão SDD:** `{session_id or 'RETROFIT'}`",
        f"- **Atualizado em:** `{now}`",
        "",
    ]
    for idx, q in enumerate(QUESTIONS, start=1):
        val = str(answers.get(q["key"], "A definir via questionário SDD no Telegram.")).strip()
        lines.extend(
            [
                f"## {idx}. {q['title']}",
                val,
                "",
            ]
        )
    return "\n".join(lines)


def render_tasks_md(project_name: str, is_retrofit: bool = False) -> str:
    """Render a Kanban TASKS.md compatible with Urdume / SDD."""
    if is_retrofit:
        return (
            f"# Kanban — {project_name}\n\n"
            "## Backlog\n"
            "- [ ] Validar `SPEC.md` com o operador via Telegram (`sdd-gate start`)\n"
            "- [ ] Confirmar cobertura de testes e segurança antes de novas features\n\n"
            "## Em Progresso\n"
            "- [ ] Alinhar código atual com especificação SDD e Always-On\n\n"
            "## Bloqueado\n"
            "- (nenhum)\n\n"
            "## Concluído\n"
            "- [x] Retrofit inicial de `.gitignore`, `SPEC.md` e `TASKS.md`\n"
        )
    return (
        f"# Kanban — {project_name}\n\n"
        "## Backlog\n"
        "- [ ] Implementar entrega core do MVP conforme `SPEC.md`\n"
        "- [ ] Validar critérios de aceite e testes automatizados\n"
        "- [ ] Publicar no GitHub e notificar Telegram\n\n"
        "## Em Progresso\n"
        "- (aguardando início após aprovação)\n\n"
        "## Bloqueado\n"
        "- (nenhum)\n\n"
        "## Concluído\n"
        "- [x] Questionário SDD respondido e `SPEC.md` aprovado\n"
    )
