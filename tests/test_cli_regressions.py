"""CLI regressions using disposable synthetic knowledge graphs."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from weekly_review.cli import app


@pytest.mark.parametrize("dry_run", [True, False])
def test_generate_uses_exact_config_file(tmp_path: Path, monkeypatch, dry_run: bool):
    """An explicit nonstandard filename must win over auto-discovery."""
    graph = tmp_path / "graph"
    graph.mkdir()
    (graph / "weekly-review.yaml").write_text("output_path: wrong-output\n", encoding="utf-8")
    (graph / "selected.yaml").write_text(
        "daily_notes_path: selected-daily\noutput_path: selected-output\n", encoding="utf-8"
    )
    daily = graph / "selected-daily"
    daily.mkdir()
    (daily / "2026-04-15.md").write_text(
        "# Next Actions\n- [ ] Inspect synthetic widget\n", encoding="utf-8"
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    args = ["generate", "2026-W16", "--config", str(graph / "selected.yaml")]
    if dry_run:
        args.append("--dry-run")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    if dry_run:
        assert "Inspect synthetic widget" in result.output
        assert not (graph / "selected-output").exists()
    else:
        output = graph / "selected-output" / "2026-W16.md"
        assert output.exists(), result.output
        assert "Inspect synthetic widget" in output.read_text(encoding="utf-8")
    assert not (graph / "wrong-output").exists()
    assert not (elsewhere / "reviews").exists()


@pytest.mark.parametrize("week", [None, "2026-W16"])
def test_preview_is_a_working_no_write_alias(tmp_path: Path, monkeypatch, week):
    """Preview must receive CLI defaults rather than Typer OptionInfo objects."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "weekly-review.yaml").write_text("output_path: reviews\n", encoding="utf-8")
    args = ["preview"] + ([week] if week else [])
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, repr(result.exception)
    assert "# Weekly Review" in result.output
    assert "Preview (dry run)" in result.output
    if week:
        assert week in result.output
    assert not (tmp_path / "reviews").exists()


def test_work_contexts_across_iso_year_boundary(tmp_path: Path):
    """Use the first supported page per day, including both ends of the ISO week."""
    config = tmp_path / "graph.yaml"
    config.write_text("work_context_path: synced\n", encoding="utf-8")
    pages = tmp_path / "synced"
    pages.mkdir()
    entries = [
        ("work-context___2025-12-29.md", "Design workshop", "Build prototype"),
        ("work-context.daily.2026-01-01.md", "Budget review", "File receipts"),
        ("work-context_2026-01-04.md", "Garden planning", "Sort seeds"),
        ("work-context.daily.2025-12-29.md", "Excluded alias", "Ignored duplicate"),
        ("work-context_2026-01-01.md", "Excluded fallback", "Ignored fallback"),
        ("work-context___2025-12-28.md", "Excluded Sunday", "Ignored before"),
        ("work-context___2026-01-05.md", "Excluded Monday", "Ignored after"),
    ]
    for filename, meeting, task in entries:
        (pages / filename).write_text(
            f"## Calendar\n- 09:00-09:30 {meeting}\n## Completed today\n- {task}\n",
            encoding="utf-8",
        )
    sources = {path: path.read_bytes() for path in pages.iterdir()}
    args = ["generate", "2026-W01", "--config", str(config)]
    runner = CliRunner()
    preview = runner.invoke(app, [*args, "--dry-run"])
    assert preview.exit_code == 0, preview.output
    assert not (tmp_path / "reviews").exists()

    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    output = tmp_path / "reviews" / "weekly" / "2026-W01.md"
    for text in (output.read_text(encoding="utf-8"), preview.output):
        assert "0 daily notes + 3 work-context files" in text
        assert "| Days with entries | 3/7 |" in text
        assert "| Completed tasks | 3 |" in text
        assert "| Meetings | 3 |" in text
        for _, meeting, task in entries[:3]:
            assert text.count(f"09:00-09:30 {meeting}") == 1
            assert text.count(f"- [x] {task}") == 1
        assert "Excluded" not in text
        assert "Ignored" not in text
    assert {path: path.read_bytes() for path in pages.iterdir()} == sources


@pytest.mark.parametrize("custom_output", [False, True])
def test_regenerate_preserves_edited_review(tmp_path: Path, custom_output: bool):
    """Leave edits intact and let the caller generate a separate copy for comparison."""
    config = tmp_path / "graph.yaml"
    config.write_text("output_path: reviews\n", encoding="utf-8")
    base_args = ["generate", "2026-W01", "--config", str(config)]
    args = base_args.copy()
    output = tmp_path / "reviews" / "2026-W01.md"
    if custom_output:
        output = tmp_path / "custom.md"
        args.extend(["--output", str(output)])
    runner = CliRunner()
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    edited = output.read_bytes() + b"\r\n## Manual addendum\r\n- Keep this note\r\n"
    output.write_bytes(edited)

    preview = runner.invoke(app, [*args, "--dry-run"])
    assert preview.exit_code == 0, preview.output
    assert output.read_bytes() == edited
    again = runner.invoke(app, args)
    assert output.read_bytes() == edited
    assert again.exit_code == 1
    assert str(output) in again.output
    assert "--output" in again.output
    assert "--dry-run" in again.output
    assert "Output written" not in again.output

    copy = tmp_path / "compare.md"
    recovery = runner.invoke(app, [*base_args, "--output", str(copy)])
    assert recovery.exit_code == 0, recovery.output
    assert "# Weekly Review" in copy.read_text(encoding="utf-8")
    assert output.read_bytes() == edited
