from pathlib import Path


def test_archive_conflicts_are_nonfatal_but_never_force_push_main():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "scrape.yml"
    ).read_text(encoding="utf-8")

    assert "git rebase --abort || true" in workflow
    assert "Live analysis and Supabase persistence remain authoritative" in workflow
    assert 'echo "::warning::GitHub archive commit conflicts' in workflow
    assert 'echo "::warning::Could not publish the optional GitHub archive' in workflow
    assert "git push origin HEAD:main" in workflow
    assert "git push --force" not in workflow
