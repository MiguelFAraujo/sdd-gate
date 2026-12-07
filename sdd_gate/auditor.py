"""Project auditor, SDD gate checker, and non-destructive scaffolder."""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .templates import SAFE_GITIGNORE_LINES, render_spec_md, render_tasks_md

REQUIRED_GITIGNORE_TOKENS = (".env", "*.db", "*.sqlite")


@dataclass
class AuditResult:
    """Structured compliance snapshot for a repository directory."""

    name: str
    path: str
    has_git: bool
    remote_url: str | None
    is_github: bool
    dirty: bool
    has_spec: bool
    spec_approved: bool
    has_tasks: bool
    has_safe_gitignore: bool
    has_readme: bool
    issues: list[str]


def _run_git(repo: Path, args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=10,
    )
    return proc.returncode, proc.stdout.strip()


def find_spec_path(repo: Path) -> Path | None:
    """Locate SPEC.md in root or .sdd/ directory."""
    for candidate in (repo / "SPEC.md", repo / ".sdd" / "SPEC.md"):
        if candidate.is_file():
            return candidate
    return None


def find_tasks_path(repo: Path) -> Path | None:
    """Locate TASKS.md in root or .sdd/ directory."""
    for candidate in (repo / "TASKS.md", repo / ".sdd" / "TASKS.md"):
        if candidate.is_file():
            return candidate
    return None


def check_safe_gitignore(repo: Path) -> bool:
    """Verify .gitignore exists and blocks secrets and local databases."""
    gi = repo / ".gitignore"
    if not gi.is_file():
        return False
    content = gi.read_text(encoding="utf-8", errors="ignore")
    return all(tok in content for tok in REQUIRED_GITIGNORE_TOKENS)


def ensure_safe_gitignore(repo: Path) -> bool:
    """Create or append missing SDD security ignores without duplicating lines."""
    gi = repo / ".gitignore"
    existing = gi.read_text(encoding="utf-8", errors="ignore").splitlines() if gi.exists() else []
    existing_set = {line.strip() for line in existing}
    to_add = [line for line in SAFE_GITIGNORE_LINES if line.strip() not in existing_set]
    if not to_add and gi.exists():
        return False
    if existing and existing[-1].strip():
        existing.append("")
    existing.extend(to_add)
    gi.write_text("\n".join(existing).rstrip() + "\n", encoding="utf-8")
    return True


def audit_repo(repo: Path) -> AuditResult:
    """Audit a single project directory against SDD + GitHub rules."""
    repo = repo.resolve()
    has_git = (repo / ".git").exists()
    remote_url: str | None = None
    dirty = False

    if has_git:
        rc, out = _run_git(repo, ["remote", "get-url", "origin"])
        if rc == 0 and out:
            remote_url = out
        else:
            rc2, remotes = _run_git(repo, ["remote", "-v"])
            if rc2 == 0 and remotes:
                remote_url = remotes.splitlines()[0].split()[1]
        rc_s, st = _run_git(repo, ["status", "--porcelain"])
        dirty = rc_s == 0 and bool(st)

    spec_path = find_spec_path(repo)
    has_spec = spec_path is not None
    spec_approved = False
    if spec_path is not None:
        txt = spec_path.read_text(encoding="utf-8", errors="ignore")
        spec_approved = ("APPROVED" in txt) and ("RETROFIT_DRAFT" not in txt)

    has_tasks = find_tasks_path(repo) is not None
    has_safe_gi = check_safe_gitignore(repo)
    has_readme = (repo / "README.md").is_file()
    is_github = bool(remote_url and "github.com" in remote_url)

    issues: list[str] = []
    if not has_git:
        issues.append("missing_git")
    elif not is_github:
        issues.append("missing_github_remote")
    if dirty:
        issues.append("uncommitted_changes")
    if not has_spec:
        issues.append("missing_spec")
    elif not spec_approved:
        issues.append("spec_not_approved")
    if not has_tasks:
        issues.append("missing_tasks")
    if not has_safe_gi:
        issues.append("unsafe_gitignore")
    if not has_readme:
        issues.append("missing_readme")

    return AuditResult(
        name=repo.name,
        path=str(repo),
        has_git=has_git,
        remote_url=remote_url,
        is_github=is_github,
        dirty=dirty,
        has_spec=has_spec,
        spec_approved=spec_approved,
        has_tasks=has_tasks,
        has_safe_gitignore=has_safe_gi,
        has_readme=has_readme,
        issues=issues,
    )


def _extract_readme_summary(repo: Path) -> str:
    readme = repo / "README.md"
    if not readme.is_file():
        return f"Projeto existente `{repo.name}` em processo de alinhamento SDD."
    lines = [ln.strip() for ln in readme.read_text(encoding="utf-8", errors="ignore").splitlines()]
    useful = [ln for ln in lines if ln and not ln.startswith("#") and not ln.startswith("![")]
    return " ".join(useful[:3])[:400] or f"Projeto `{repo.name}`."


def scaffold_repo(repo: Path, name: str | None = None, approve: bool = False) -> dict[str, bool]:
    """Create missing .gitignore, SPEC.md, and TASKS.md without overwriting existing docs."""
    repo = repo.resolve()
    proj_name = name or repo.name
    changed = {
        "gitignore": ensure_safe_gitignore(repo),
        "spec": False,
        "tasks": False,
    }
    if find_spec_path(repo) is None:
        summary = _extract_readme_summary(repo)
        status = "APPROVED" if approve else "RETROFIT_DRAFT"
        answers = {
            "problem": summary,
            "audience": "Operador IDT-Lab / Kali (a confirmar via Telegram se houver novas features).",
            "scope": "Escopo atual preservado em retrofit SDD; novas features exigem questionário SDD.",
            "stack": "Inferida do repositório existente; manter compatibilidade.",
            "security": "Proteger `.env`, chaves, credenciais e bancos SQLite via `.gitignore`.",
            "acceptance": "Execução da suíte de testes existente e validação sintática/HTTP antes de commit.",
            "always_on": "Se aplicável: Inbox durável, Timers sem loop, Memória persistente, Gate humano e Outbox.",
        }
        (repo / "SPEC.md").write_text(
            render_spec_md(proj_name, str(repo), "retrofit", answers, status=status),
            encoding="utf-8",
        )
        changed["spec"] = True

    if find_tasks_path(repo) is None:
        (repo / "TASKS.md").write_text(
            render_tasks_md(proj_name, is_retrofit=not approve),
            encoding="utf-8",
        )
        changed["tasks"] = True
    return changed


def scan_roots(roots: list[Path]) -> list[dict]:
    """Audit all immediate project directories under the given roots."""
    results: list[dict] = []
    for root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                results.append(asdict(audit_repo(child)))
    return results
