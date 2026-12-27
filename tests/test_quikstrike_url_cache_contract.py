from pathlib import Path


def test_quikstrike_url_cache_is_encrypted_in_actions_restore_and_save():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "scrape.yml"
    ).read_text(encoding="utf-8")

    restore_start = workflow.index("- name: Restore durable basis memory")
    restore_end = workflow.index("- uses: actions/setup-python", restore_start)
    restore = workflow[restore_start:restore_end]

    save_start = workflow.index("- name: Save durable OI runtime state")
    save_end = workflow.index("- name: Enforce persistence health", save_start)
    save = workflow[save_start:save_end]

    assert ".runtime/quikstrike_url.enc" in restore
    assert ".runtime/quikstrike_url.json" not in restore
    assert ".runtime/quikstrike_url.enc" in save
    assert ".runtime/quikstrike_url.json" not in save
    assert "- name: Decrypt cached QuikStrike URL fallback" in workflow
    assert "- name: Encrypt QuikStrike URL fallback" in workflow
    assert "openssl enc -d -aes-256-cbc -pbkdf2 -in .runtime/quikstrike_url.enc" in workflow
    assert "openssl enc -aes-256-cbc -salt -pbkdf2 -in .runtime/quikstrike_url.json" in workflow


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
