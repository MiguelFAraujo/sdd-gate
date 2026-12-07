# SDD Gate — Spec-Driven Development & Always-On Telegram Gate

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)
![Architecture](https://img.shields.io/badge/architecture-Always--On%205--Blocks-orange)

Motor local-first que combina **Vibe Coding Sensato (Spec-Driven Development / Urdume)** com a **arquitetura Always-On de 5 blocos** (Event Inbox, Timers, Memory, Permissions, Outbox) para exigir especificação aprovada via **Telegram** antes de escrever código em qualquer novo projeto ou refatoração.

---

## Arquitetura (5 Blocos Always-On)

| Bloco | Implementação | Papel |
|---|---|---|
| **Event Inbox** | Tabela SQLite `inbox_events` | Fila durável e idempotente de questionários, respostas, aprovações e auditorias |
| **Timers** | Tabela `timers` + `sdd-gate tick` (`systemd`) | Lembretes automáticos para questionários pendentes (respeitando silêncio 22h–07h) |
| **Memory** | Tabelas `sessions` e `project_registry` | Estado persistente das respostas SDD e inventário de conformidade dos repositórios |
| **Permissions** | `sdd-gate check` / `sdd-gate approve` | Trava humana que bloqueia codificação sem `SPEC.md`, `TASKS.md` e `.gitignore` seguro |
| **Outbox** | Tabela `outbox_messages` + Bot API Telegram | Despacho idempotente de questionários e notificações de publicação para o operador |

---

## Instalação & Uso

```bash
git clone https://github.com/MiguelFAraujo/sdd-gate.git
cd sdd-gate
python3 -m unittest discover -s tests -v
```

### Comandos Principais

```bash
# 1. Abrir questionário SDD no Telegram antes de codar
python3 -m sdd_gate.cli start --name meu-app --repo /caminho/meu-app --kind agent

# 2. Registrar respostas recebidas do Telegram (via Hermes ou CLI)
python3 -m sdd_gate.cli answer --id SDD-XXXXXX --text "1. ... 2. ..." --auto-approve

# 3. Verificar trava SDD antes de editar código
python3 -m sdd_gate.cli check --repo /caminho/meu-app

# 4. Auditar projetos existentes e criar scaffold seguro (.gitignore, SPEC.md, TASKS.md)
python3 -m sdd_gate.cli audit --roots ~/projects ~/services
python3 -m sdd_gate.cli scaffold --repo /caminho/legado
```

---

## Segurança

- Zero tokens ou chaves no repositório: lê `TELEGRAM_BOT_TOKEN` e `TELEGRAM_HOME_CHANNEL` em tempo de execução a partir de `~/.hermes/.env` ou variáveis de ambiente.
- `.gitignore` automático protege `.env`, chaves privadas (`*.pem`, `*.key`, `id_ed25519*`) e bancos locais (`*.db`, `*.sqlite*`).
