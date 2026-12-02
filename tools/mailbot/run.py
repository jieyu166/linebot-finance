"""mailbot entry point.

Run from the private working dir (e.g. ``local/mailbot/``) which holds
``.env``, ``rules.yaml``, ``credentials.json``, ``token.json`` and ``log/``::

    python <repo>/tools/mailbot/run.py --dry-run
"""
import argparse
import datetime as dt
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mailbot import importer  # noqa: E402
from mailbot.config import Settings, load_env  # noqa: E402
from mailbot.gmail_client import GmailClient  # noqa: E402
from mailbot.processor import format_diag, run_once  # noqa: E402
from mailbot.rules import load_rules  # noqa: E402


def format_table(outcomes) -> str:
    rows = [("status", "posted", "bank", "message", "subject", "reason")]
    for o in outcomes:
        posted = f"{o.posted}/{o.pdfs}"
        if o.text_lengths and not o.posted:
            posted += " len=" + ",".join(str(n) for n in o.text_lengths)
        reason = " ".join(x for x in (o.reason, format_diag(o.diags)) if x)
        rows.append((o.status, posted, o.bank, o.message_id, o.subject[:40], reason))
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]) - 1)]
    lines = ["  ".join(str(c).ljust(w) for c, w in zip(r, widths)) + "  " + str(r[-1]) for r in rows]
    counts = {s: sum(1 for o in outcomes if o.status == s) for s in ("done", "fail", "skip")}
    lines.append(f"total={len(outcomes)} done={counts['done']} fail={counts['fail']} skip={counts['skip']}")
    return "\n".join(lines)


AUTH_HINT = "Gmail 授權失效，請刪除 local/mailbot/token.json 後手動執行 run.py --dry-run 重新授權"


def describe_startup_error(e: Exception) -> str:
    """Short, secret-free description of a failure that stopped the whole run."""
    name = type(e).__name__
    if name == "AuthRequired" or "invalid_grant" in str(e):
        return AUTH_HINT
    if name in ("RefreshError", "TransportError"):
        return "無法連線 Google 更新 Gmail 授權（可能是暫時性網路問題），下次執行會再試"

    return f"mailbot 執行中斷（{name}），請查看 local/mailbot/log"


def report_startup_failure(settings, message: str, dry_run: bool, log_dir) -> None:
    """Log the failure and (real runs only) push a LINE alert. Never raises."""
    try:
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
            now = dt.datetime.now()
            with open(os.path.join(log_dir, f"{now:%Y-%m-%d}.log"), "a", encoding="utf-8") as f:
                f.write("\t".join([now.strftime("%H:%M:%S"), "dry-run" if dry_run else "run",
                                   "-", "abort", message]) + "\n")
    except OSError:
        pass
    if dry_run or not (settings.GAS_IMPORT_URL and settings.WEBAPP_TOKEN):
        return
    try:
        importer.post_notify(settings.GAS_IMPORT_URL, settings.WEBAPP_TOKEN, message)
    except Exception:  # noqa: BLE001
        pass


def main(argv=None, client=None) -> int:
    p = argparse.ArgumentParser(description="Gmail statement bot")
    p.add_argument("--dry-run", action="store_true", help="list + extract only; no POST, no labels")
    p.add_argument("--message-id", help="process only this Gmail message id")
    p.add_argument("--unattended", action="store_true",
                   help="never open a browser for Gmail authorization; abort and alert instead")
    p.add_argument("--rules", default="rules.yaml")
    p.add_argument("--env", default=".env")
    p.add_argument("--log-dir", default="log")
    a = p.parse_args(argv)

    env = load_env(a.env)
    settings = Settings.from_env(env)
    rules = load_rules(a.rules)
    if not a.dry_run and not (settings.GAS_IMPORT_URL and settings.WEBAPP_TOKEN):
        print("GAS_IMPORT_URL / WEBAPP_TOKEN missing in env file", file=sys.stderr)
        return 2
    try:
        if client is None:
            client = GmailClient("credentials.json", "token.json", interactive=not a.unattended)
        outcomes = run_once(settings, rules, env, client, a.dry_run,
                            only_message_id=a.message_id, log_dir=a.log_dir)
    except Exception as e:  # noqa: BLE001
        message = describe_startup_error(e)
        report_startup_failure(settings, message, a.dry_run, a.log_dir)
        print(message, file=sys.stderr)
        return 3
    print(format_table(outcomes))
    return 1 if any(o.status == "fail" for o in outcomes) else 0


if __name__ == "__main__":
    sys.exit(main())
