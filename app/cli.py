"""Server commands (run in the terminal, not in the browser)."""
import csv
import json
from pathlib import Path

import click

from .services import ServiceError
from .services import account_service as accounts

# Which final state each role may have in the demo-accounts file (Table 3.3).
SEED_STATES = {
    "admin": ("active",),
    "patient": ("active", "deactivated"),
    "doctor": ("active", "pending", "rejected", "deactivated"),
}
SEED_COLUMNS = ("role", "full_name", "email", "password", "licence_number", "state")
SEED_FILE = "demo_accounts.csv"


def register_cli(app):
    @app.cli.command("create-admin")
    @click.option("--name", prompt="Full name")
    @click.option("--email", prompt="E-mail")
    @click.password_option(prompt="Password (at least 8 characters)")
    def create_admin(name, email, password):
        """Create an administrator account (D25: never possible through the website)."""
        try:
            user = accounts.create_admin(name, email, password)
        except ServiceError as e:
            raise click.ClickException(str(e))
        click.echo(f"Administrator account created: {user.email}")

    @app.cli.command("set-password")
    @click.option("--email", prompt="E-mail of the account")
    @click.password_option(prompt="New password (at least 8 characters)")
    def set_password(email, password):
        """Set a new password for any account (D81: for the server operator, if e-mail is not available)."""
        try:
            user = accounts.set_password(email, password)
        except ServiceError as e:
            raise click.ClickException(str(e))
        click.echo(f"Password changed for {user.email}. All sessions of this account have ended.")

    @app.cli.command("unlock-login")
    @click.option("--email", prompt="E-mail address that is locked")
    def unlock_login(email):
        """End the login pause of an e-mail address at once (D117: for someone who cannot wait the 15 minutes)."""
        if accounts.unlock_login(email):
            click.echo(f"Logging in with {accounts.normalise_email(email)} is possible again.")
        else:
            click.echo("Nothing to do: there are no recent failed logins for this e-mail address.")

    @app.cli.command("mail-check")
    @click.option("--to", prompt="Send the test e-mail to (any address; a Mailtrap inbox catches it)")
    def mail_check(to):
        """Check the e-mail settings: show them (never the password) and send one test e-mail (step 5.4)."""
        from .services import notification_service as notes
        try:
            address = accounts.check_email(to)
        except ServiceError as e:
            raise click.ClickException(str(e))
        for name, value in notes.mail_settings().items():
            click.echo(f"{name:<11} {value}")
        ok, reason = notes.send_test(address)
        if not ok:
            click.echo(f"\nFAILED: {reason}")
            raise SystemExit(1)
        click.echo(f"\nOK: the test e-mail was handed to the mail server for {address}." if app.config.get("MAIL_SERVER")
                   else "\nNothing was sent: MAIL_SERVER is empty, so the e-mail was only printed above (development mode).")

    @app.cli.command("list-users")
    @click.option("--role", type=click.Choice(("patient", "doctor", "admin")), help="Show only this role.")
    def list_users(role):
        """List the accounts (role, state, e-mail, name). Passwords are stored only as hashes and are never shown."""
        users = sorted(accounts.search_users(role=role), key=lambda u: (("admin", "doctor", "patient").index(u.role), u.id))
        if not users:
            click.echo("No accounts yet.")
            return
        click.echo(f"{'Role':<8} {'State':<12} {'E-mail':<34} Name")
        for u in users:
            click.echo(f"{u.role:<8} {u.status:<12} {u.email:<34} {u.full_name}")
        click.echo(f"\n{len(users)} account(s). Forgot a password? flask set-password --email <e-mail>")

    @app.cli.command("seed-demo")
    @click.option("--file", "path", type=click.Path(dir_okay=False), default=None,
                  help=f"CSV file with the accounts (default: {SEED_FILE} in the project folder).")
    @click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
    @click.option("--no-cases", is_flag=True, help="Create only the accounts, not the sample cases.")
    @click.option("--images", "images", type=click.Path(file_okay=False), default=None,
                  help="Folder with the sample X-rays and demo_images.csv (default: ml/data/demo_images, setting DEMO_IMAGES_DIR).")
    def seed_demo(path, yes, no_cases, images):
        """Create the fictional demo accounts (D97) and the sample cases (D121).

        Existing e-mails are skipped, so the command can be run again safely. The sample cases are made from the
        X-rays in ml/data/demo_images (python -m ml.select_demo_images); no e-mail is sent."""
        path = Path(path) if path else Path(app.root_path).parent / SEED_FILE
        if not path.is_file():
            raise click.ClickException(f"File not found: {path}")
        with path.open(encoding="utf-8-sig", newline="") as f:      # utf-8-sig: also files saved by Excel
            reader = csv.DictReader(f)
            missing = [c for c in SEED_COLUMNS if c not in (reader.fieldnames or [])]
            if missing:
                raise click.ClickException(f"{path.name}: missing column(s): {', '.join(missing)}")
            rows = [(n, {k: (v or "").strip() for k, v in r.items() if k}) for n, r in enumerate(reader, start=2)]
        problems = []
        for n, r in rows:
            if r["role"] not in SEED_STATES:
                problems.append(f"line {n}: role must be one of {', '.join(SEED_STATES)}")
            elif r["state"] not in SEED_STATES[r["role"]]:
                problems.append(f"line {n}: a {r['role']} can only be {' / '.join(SEED_STATES[r['role']])}")
        if problems:
            raise click.ClickException("Nothing was created. Please fix the file:\n  " + "\n  ".join(problems))
        if not yes:
            click.confirm(f"This creates {len(rows)} demo account(s) with KNOWN passwords from {path.name}.\n"
                          "Use it only on your own computer, never on a public server. Continue?", abort=True)

        from .models import User
        from .extensions import db
        rows.sort(key=lambda nr: nr[1]["role"] != "admin")          # administrators first: they approve the doctors
        created = skipped = failed = 0
        for n, r in rows:
            label = f"{r['role']:<8} {r['state']:<12} {r['email']:<34}"
            if accounts.find_by_email(r["email"]):
                skipped += 1
                click.echo(f"{label} already exists - not changed")
                continue
            try:
                # Approving, rejecting and deactivating are done "by" an administrator, as on the website.
                admin = db.session.execute(db.select(User).where(User.role == "admin", User.status == "active")
                                           .order_by(User.id)).scalars().first()
                needs_admin = r["state"] in ("rejected", "deactivated") or (r["role"] == "doctor" and r["state"] == "active")
                if needs_admin and admin is None:
                    raise ServiceError("an active administrator is needed first "
                                       "(add an admin line to the file or run flask create-admin)")
                if r["role"] == "admin":
                    user = accounts.create_admin(r["full_name"], r["email"], r["password"])
                elif r["role"] == "patient":
                    user = accounts.register_patient(r["full_name"], r["email"], r["password"])
                else:
                    user = accounts.register_doctor(r["full_name"], r["email"], r["password"], r["licence_number"])
                if r["role"] == "doctor" and r["state"] != "pending":
                    accounts.decide_doctor(admin, user.id, approve=r["state"] != "rejected", notify=False)
                if r["state"] == "deactivated":
                    accounts.set_active(admin, user.id, active=False, notify=False)
            except ServiceError as e:
                db.session.rollback()
                failed += 1
                click.echo(f"{label} NOT created (line {n}): {e}")
                continue
            created += 1
            click.echo(f"{label} created")
        click.echo(f"\nCreated: {created}, already existed: {skipped}, failed: {failed}.")
        if failed:
            raise SystemExit(1)
        if no_cases:
            return
        _seed_cases(Path(images) if images else Path(app.config["DEMO_IMAGES_DIR"]))

    def _seed_cases(folder):
        """Step 7.1: the sample cases, made with the real AI model (if it is ready) and the real service functions."""
        from .services import demo_service
        click.echo("\nSample cases (the AI model is loaded now; this can take a few seconds) ...")
        report = demo_service.seed_cases(folder)
        if report.skipped_reason:
            click.echo(f"No sample cases: {report.skipped_reason}.")
            return
        click.echo(f"{'Case':<6} {'Patient':<9} {'State':<14} {'Urgency':<8} {'Expected':<9} What it shows")
        for row in report.rows:
            sc = row["scenario"]
            if row["case_id"] is None:
                click.echo(f"{'-':<6} {sc.patient.split('@')[0]:<9} not created: {row['note']}")
                continue
            click.echo(f"#{row['case_id']:<5} {sc.patient.split('@')[0]:<9} {row['status']:<14} {row['urgency'] or '-':<8} "
                       f"{row['expected'] or '-':<9} {sc.story}")
        click.echo(f"\nSample cases created: {report.created} of {len(report.rows)}. No e-mail was sent.")
        if report.ai_failed:
            click.echo(f"WARNING: the AI did not answer for {report.ai_failed} case(s), so they are 'AI Failed' (Medium). "
                       "Check `flask model-info` and MODEL_SHA256 in .env, delete the instance folder and start again.")
        elif report.urgency_differs:
            click.echo(f"NOTE: {report.urgency_differs} case(s) show a different urgency than demo_images.csv expects. "
                       "This is possible if the model file is not the Phase 1 model.")

    @app.cli.command("demo-check")
    def demo_check():
        """Is the clinic ready for the demonstration? Reads only; sends nothing (step 7.6, D125)."""
        from .services import demo_service
        tag = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
        lines = demo_service.check_ready()
        for line in lines:
            click.echo(f"{tag[line.level]} {line.name:<14} {line.detail}")
        failed = sum(1 for line in lines if line.level == "fail")
        warned = sum(1 for line in lines if line.level == "warn")
        if failed:
            click.echo(f"\nNOT READY: {failed} problem(s) above. Fix them, then run this command again.")
            raise SystemExit(1)
        if warned:
            click.echo(f"\nREADY, with {warned} warning(s): the demonstration works, but read them first.")
        else:
            click.echo("\nREADY for the demonstration.")

    @app.cli.command("security-check")
    def security_check():
        """Look at the security controls of this installation (SC-01 ... SC-20). Reads only (step 7.4, D127)."""
        from .services import security_service
        tag = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
        lines = security_service.check_security(app)
        for line in lines:
            click.echo(f"{tag[line.level]} {line.name:<22} {line.detail}")
        click.echo(f"\nNot checked here (they need a logged-in user, the automated tests prove them): "
                   f"{', '.join(security_service.TESTS_ONLY)}.  Run: python -m pytest")
        failed = sum(1 for line in lines if line.level == "fail")
        warned = sum(1 for line in lines if line.level == "warn")
        if failed:
            click.echo(f"\nNOT SECURE: {failed} problem(s) above. Fix them, then run this command again.")
            raise SystemExit(1)
        if warned:
            click.echo(f"\nOK, with {warned} warning(s): read them first.")
        else:
            click.echo(f"\nAll {len(lines)} checks passed.")

    @app.cli.command("model-info")
    @click.option("--test", "test_image", type=click.Path(exists=True, dir_okay=False),
                  help="Also pre-screen this X-ray image and show the result and the time.")
    def model_info(test_image):
        """Show the AI model files and their SHA-256 (SC-16, D63, D88)."""
        from .services.ai_service import ai, sha256_of
        folder = app.config["MODEL_DIR"]
        weights, config_file = folder / "medscan_model.pt", folder / "model_config.json"
        click.echo(f"Model folder       : {folder}")
        if not weights.is_file() or not config_file.is_file():
            raise click.ClickException("medscan_model.pt and/or model_config.json are missing in this folder "
                                       "(see ml/models/README.md).")
        config = json.loads(config_file.read_text(encoding="utf-8"))
        click.echo(f"Model              : {config.get('architecture')} (exported {config.get('exported', '?')}, "
                   f"PyTorch {config.get('pytorch_version', '?')})")
        click.echo(f"Classes            : {', '.join(config.get('classes', []))}")
        click.echo(f"File size          : {weights.stat().st_size / 1e6:.1f} MB")
        digest = sha256_of(weights)
        click.echo(f"SHA-256 of the file: {digest}")
        expected = app.config["MODEL_SHA256"]
        if not expected:
            click.echo("MODEL_SHA256 (.env): not set -> the AI stays switched off.")
            click.echo(f"\nIf this is the model you exported in Phase 1, add this line to .env:\n\nMODEL_SHA256={digest}\n")
        elif expected == digest:
            click.echo("MODEL_SHA256 (.env): matches the file. The AI will be used.")
        else:
            click.echo("MODEL_SHA256 (.env): DIFFERENT from the file -> the AI stays switched off.\n"
                       "The model file was changed or replaced. Use only the file you exported yourself.")
        if test_image:
            from .services.case_service import percent, urgency_for
            try:
                result = ai().predict(str(test_image))
            except Exception as e:
                raise click.ClickException(f"AI not available: {e}")
            urgency, reason = urgency_for(result["predicted_class"], result["confidence"], app.config["URGENCY_THRESHOLD"])
            click.echo(f"\nTest image         : {test_image}")
            # the same whole, rounded-down percentage as everywhere in MedScan (D89), plus the exact value
            click.echo(f"AI suggestion      : {result['predicted_class']} ({percent(result['confidence'])} %, "
                       f"exact {result['confidence']:.4f})")
            click.echo(f"Urgency (Table 3.4): {urgency.capitalize()} - {reason}")
            click.echo(f"Prediction time    : {result['inference_ms']:.0f} ms (NFR-03: under 5000 ms)")
            click.echo(f"Model version      : {result['model_version']}")

    @app.cli.command("ai-retry")
    def ai_retry():
        """Pre-screen cases that stayed 'Submitted' (e.g. the server stopped during the AI step, D36, D92)."""
        from .services import case_service
        stuck = case_service.stuck_cases()
        if not stuck:
            click.echo("No case is waiting for the AI step.")
            return
        for case in stuck:
            case = case_service.screen_case(case.id)
            click.echo(f"Case #{case.id}: {case_service.ADMIN_LABEL[case.status]}")
