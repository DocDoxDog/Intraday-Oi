from pathlib import Path


def _step_block(workflow: str, start: str, end: str) -> str:
    start_index = workflow.index(start)
    end_index = workflow.index(end, start_index + len(start))
    return workflow[start_index:end_index]


def test_telegram_recipient_registry_decrypts_its_own_encrypted_file():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "scrape.yml"
    ).read_text(encoding="utf-8")
    telegram = _step_block(
        workflow,
        "- name: Decrypt cached Telegram recipient registry",
        "- name: Decrypt cached QuikStrike URL fallback",
    )
    command = next(
        line.strip()
        for line in telegram.splitlines()
        if line.strip().startswith("if openssl enc -d")
    )
    assert "-in .runtime/telegram_recipients.enc" in command
    assert "-out .runtime/telegram_recipients.json" in command
    assert "quikstrike_url" not in telegram


def test_quikstrike_url_decrypts_its_own_encrypted_file_in_one_shell_command():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "scrape.yml"
    ).read_text(encoding="utf-8")
    quikstrike = _step_block(
        workflow,
        "- name: Decrypt cached QuikStrike URL fallback",
        "- name: Restore Playwright browser cache",
    )
    command = next(
        line.strip()
        for line in quikstrike.splitlines()
        if line.strip().startswith("if openssl enc -d")
    )
    assert "-in .runtime/quikstrike_url.enc" in command
    assert "-out .runtime/quikstrike_url.json" in command
    assert not command.endswith("\\")
    assert "telegram_recipients" not in quikstrike


def test_quikstrike_url_cache_is_encrypted_in_actions_restore_and_save():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "scrape.yml"
    ).read_text(encoding="utf-8")

    restore = _step_block(
        workflow,
        "- name: Restore durable basis memory",
        "- uses: actions/setup-python",
    )
    save = _step_block(
        workflow,
        "- name: Save durable OI runtime state",
        "- name: Enforce persistence health",
    )
    quikstrike_encrypt = _step_block(
        workflow,
        "- name: Encrypt QuikStrike URL fallback",
        "- name: Archive trade journal and OHLCV",
    )

    assert ".runtime/quikstrike_url.enc" in restore
    assert ".runtime/quikstrike_url.json" not in restore
    assert ".runtime/quikstrike_url.enc" in save
    assert ".runtime/quikstrike_url.json" not in save
    assert "openssl enc -aes-256-cbc -salt -pbkdf2 -in .runtime/quikstrike_url.json -out .runtime/quikstrike_url.enc" in quikstrike_encrypt


def test_live_and_preflight_steps_pin_expected_supabase_project():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "scrape.yml"
    ).read_text(encoding="utf-8")
    assert workflow.count(
        "OI_EXPECTED_SUPABASE_PROJECT_REF: rkrzwvplorbwvzgpcokw"
    ) >= 3
