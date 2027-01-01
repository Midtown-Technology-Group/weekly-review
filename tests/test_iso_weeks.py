"""Exercise ISO week selection through the CLI with disposable journals."""

from datetime import date, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from weekly_review import cli


@pytest.fixture
def graph(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep configuration, sources and generated files inside the test graph."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "weekly-review.yaml").write_text("output_path: reviews\n", encoding="utf-8")
    (tmp_path / "daily").mkdir()
    return tmp_path


def test_new_year_comparison_preserves_previous_review(
    graph: Path, monkeypatch: pytest.MonkeyPatch
):
    """January 1, 2027 belongs to 2026-W53, even when reading W52 for comparison."""

    class NewYearsDay(date):
        @classmethod
        def today(cls):
            return cls(2027, 1, 1)

    monkeypatch.setattr(cli, "date", NewYearsDay)
    for day, task in [
        ("2026-12-20", "Outside before"),
        ("2026-12-21", "Comparison Monday"),
        ("2027-01-01", "New Year"),
        ("2027-01-03", "Review Sunday"),
        ("2027-01-04", "Outside after"),
    ]:
        (graph / "daily" / f"{day}.md").write_text(f"- [ ] {task}\n", encoding="utf-8")

    reviews = graph / "reviews"
    reviews.mkdir()
    previous = reviews / "2026-W52.md"
    original = b"Edited comparison review\r\n"
    previous.write_bytes(original)
    runner = CliRunner()
    args = ["generate", "--include-last-week"]
    preview = runner.invoke(cli.app, [*args, "--dry-run"])
    assert preview.exit_code == 0, preview.output
    assert list(reviews.iterdir()) == [previous]
    assert previous.read_bytes() == original

    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert previous.read_bytes() == original
    assert "Week: 2026-W53" in result.output
    assert "2026-12-21 to 2027-01-03" in result.output
    for text in (preview.output, (reviews / "2026-W53.md").read_text(encoding="utf-8")):
        assert "# Weekly Review — 2026-W53" in text
        assert "| Days with entries | 3/14 |" in text
        assert "Comparison Monday" in text
        assert "New Year" in text
        assert "Review Sunday" in text
        assert "Outside" not in text


@pytest.mark.parametrize(
    ("selection", "week", "start", "end"),
    [
        (["2026-w1"], "2026-W01", "2025-12-29", "2026-01-04"),
        (["2026-W53"], "2026-W53", "2026-12-28", "2027-01-03"),
        (["--start-date", "2027-01-01"], "2027-W01", "2027-01-01", "2027-01-07"),
        (
            ["--start-date", "2026-12-24", "--end-date", "2027-01-05"],
            "2026-W53",
            "2026-12-24",
            "2027-01-05",
        ),
    ],
)
def test_comparison_extends_only_the_input_range(
    graph: Path, selection: list[str], week: str, start: str, end: str
):
    """Keep the original midpoint for custom ranges and honor explicit weeks."""
    runner = CliRunner()
    args = ["generate", *selection, "--dry-run"]
    plain = runner.invoke(cli.app, args)
    extended = runner.invoke(cli.app, [*args, "--include-last-week"])
    for result in (plain, extended):
        assert result.exit_code == 0, result.output
        assert f"# Weekly Review — {week}" in result.output
    assert f"Date range: {start} to {end}" in plain.output
    comparison_start = date.fromisoformat(start) - timedelta(weeks=1)
    assert f"Date range: {comparison_start} to {end}" in extended.output
    assert not (graph / "reviews").exists()


def test_first_iso_week_requires_a_representable_comparison(graph: Path):
    """Keep the four-digit ISO year and reject comparison dates before year one."""
    runner = CliRunner()
    args = ["generate", "0001-W01"]
    result = runner.invoke(cli.app, [*args, "--include-last-week"])
    assert result.exit_code == 2, result.output
    assert "earliest supported date" in result.output
    assert not (graph / "reviews").exists()

    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "Week: 0001-W01" in result.output
    assert (graph / "reviews" / "0001-W01.md").is_file()


@pytest.mark.parametrize(
    "week",
    [
        "2026-W00",
        "2026-W54",
        "2025-W53",
        "2026-W01-W02",
        "２０２６-W53",
        "2026-W５３",
        "0000-W01",
        "10000-W01",
        "9999-W52",
        "",
    ],
)
def test_invalid_week_cannot_write_a_review(graph: Path, week: str):
    """Reject invalid calendar weeks, malformed labels and unrepresentable years."""
    result = CliRunner().invoke(cli.app, ["generate", week])
    assert result.exit_code == 2, result.output
    assert "Invalid" in result.output
    assert "Parsing daily notes" not in result.output
    assert not (graph / "reviews").exists()
