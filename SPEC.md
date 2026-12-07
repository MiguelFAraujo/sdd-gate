# SDD Gate — Spec-Driven Development + Always-On Agent Engine

Status: APPROVED (Core Infrastructure)
Version: 1.0.0

## 1. Problema & Objetivo
Evitar "Vibe Coding" direto no código sem especificação prévia, garantindo que todo novo projeto, serviço ou refatoração passe por um questionário SDD estruturado no Telegram antes da implementação e siga os 5 blocos de arquitetura Always-On.

## 2. Público / Operador
- Operador único: Miguel (`TELEGRAM_CHAT_ID: 1008088231`) via Telegram/Termux, Hermes, Antigravity, Codex, Claude Code e OpenCode.
- Execução distribuída: **IDT-Lab** (`100.104.13.42`, cérebro SQLite + Telegram + `gh`) e **Kali** (estação de desenvolvimento via SSH).

## 3. Escopo MVP
- **Entra:**
  - Engine SQLite Always-On (Event Inbox, Timers, Memory/Sessions, Permissions/Gate, Outbox Telegram).
  - CLI `sdd-gate` (`start`, `answer`, `approve`, `check`, `render`, `audit`, `scaffold`, `tick`, `notify`, `list`).
  - Questionário de 7 perguntas enviadas no Telegram (`1008088231`).
  - Geração automática de `SPEC.md`, `TASKS.md` (Kanban) e `.gitignore` seguro.
  - Proxy CLI no Kali para operar a mesma base no IDT-Lab via SSH.
- **Não Entra:**
  - Polling paralelo no `TELEGRAM_BOT_TOKEN` do Hermes (o Hermes Gateway continua dono exclusivo do `getUpdates`; `sdd-gate` usa `sendMessage` no Outbox e skill do Hermes para registrar respostas).

## 4. Stack & Infraestrutura
- Python 3 (apenas Standard Library: `sqlite3`, `urllib.request`, `argparse`, `json`, `pathlib`, `subprocess`).
- Banco SQLite: `~/.hermes/sdd_gate.db` no IDT-Lab.
- Timer `systemd --user`: `sdd-gate-tick.timer` a cada 15 minutos.

## 5. Segurança & Dados
- Token do Telegram lido dinamicamente de `~/.hermes/.env` em tempo de execução (nunca gravado no código, logs ou Git).
- `.gitignore` obrigatório bloqueando `.env`, `*.db`, `*.sqlite*`, chaves privadas e caches.

## 6. Critérios de Aceite
- Suíte `python3 -m unittest discover -s tests` 100% verde (incluindo fluxo completo Inbox → Questionário → Respostas → Render → Approve → Check Gate → Outbox mockado + Audit).
- `sdd-gate check` bloqueia (exit 1) projeto sem `SPEC.md`/`TASKS.md`/aprovação e libera (exit 0) após aprovação.
- Publicado no GitHub (`MiguelFAraujo/sdd-gate`) e notificado no Telegram.

## 7. Arquitetura Always-On (5 Blocos)
1. **Event Inbox (`inbox_events`)**: registro durável idempotente de eventos SDD.
2. **Timers (`timers`)**: lembretes de questionários pendentes (>6h, respeitando horário de silêncio 22h–07h).
3. **Memory (`sessions`, `projects`)**: estado persistente das especificações e repositórios.
4. **Permissions (`check` / `approve`)**: gate de aprovação humana antes de codificar.
5. **Outbox (`outbox_messages`)**: fila de saída idempotente para Telegram (`1008088231`).
