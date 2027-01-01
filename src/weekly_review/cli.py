"""CLI for weekly review generator."""

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from weekly_review.config import load_config, Config
from weekly_review.parser import parse_daily_notes, parse_work_contexts
from weekly_review.extractor import extract_all_content
from weekly_review.aggregator import create_weekly_review
from weekly_review.writer import write_weekly_review
from weekly_review.models import WeeklyReview


app = typer.Typer(
    name="weekly-review",
    help="Automated GTD weekly review generator for Logseq knowledge graphs",
    rich_markup_mode="rich",
)
console = Console()


def parse_date_string(date_str: Optional[str]) -> Optional[date]:
    """Parse a date string in YYYY-MM-DD format."""
    if not date_str:
        return None
    try:
        return date.fromisoformat(date_str)
    except ValueError:
        raise typer.BadParameter(f"Invalid date format: {date_str}. Use YYYY-MM-DD (e.g., 2026-04-15)")


def get_iso_week_dates(year: int, week: int) -> tuple[date, date]:
    """Return the Monday and Sunday of a valid ISO week."""
    return date.fromisocalendar(year, week, 1), date.fromisocalendar(year, week, 7)


def get_current_iso_week() -> tuple[int, int]:
    """Get current ISO year and week number."""
    today = date.today()
    iso_cal = today.isocalendar()
    return iso_cal.year, iso_cal.week


def parse_week_string(week_str: str) -> tuple[int, int]:
    """Validate an ISO week, retaining support for lowercase w and single digits."""
    match = re.fullmatch(r"(\d{4})-[Ww](\d{1,2})", week_str, flags=re.ASCII)
    if not match:
        raise typer.BadParameter(f"Invalid week format: {week_str}. Use YYYY-W## (e.g., 2026-W16)")

    year, week = map(int, match.groups())
    try:
        # A full review must be representable through Sunday.
        date.fromisocalendar(year, week, 7)
    except (ValueError, OverflowError) as exc:
        raise typer.BadParameter(f"Invalid ISO week: {week_str}") from exc
    return year, week


def _input_start(start: date, include_last_week: bool) -> date:
    """Extend the input window without changing the requested review period."""
    if not include_last_week:
        return start
    try:
        return start - timedelta(weeks=1)
    except OverflowError as exc:
        raise typer.BadParameter("Comparison starts before the earliest supported date") from exc


def get_date_range(
    week: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    include_last_week: bool = False
) -> tuple[date, date]:
    """Determine date range from various input options."""
    if week is not None:
        start, end = get_iso_week_dates(*parse_week_string(week))
    elif start_date:
        start, end = start_date, end_date or start_date + timedelta(days=6)
    else:
        start, end = get_iso_week_dates(*get_current_iso_week())

    return _input_start(start, include_last_week), end


def generate_date_range(start: date, end: date) -> list[date]:
    """Generate list of dates from start to end inclusive."""
    dates = []
    current = start
    while current <= end:
        dates.append(current)
        current += timedelta(days=1)
    return dates


@app.command()
def generate(
    week: Optional[str] = typer.Argument(
        None,
        help="ISO week to generate for (e.g., '2026-W16'). Defaults to current week."
    ),
    start_date: Optional[str] = typer.Option(
        None, "--start-date", "-s",
        help="Start date in YYYY-MM-DD format (overrides week)",
    ),
    end_date: Optional[str] = typer.Option(
        None, "--end-date", "-e",
        help="End date in YYYY-MM-DD format (requires --start-date)",
    ),
    include_last_week: bool = typer.Option(
        False, "--include-last-week", "-l",
        help="Include seven earlier days without changing the review week."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", "-d",
        help="Preview to stdout, don't write file"
    ),
    output_path: Optional[Path] = typer.Option(
        None, "--output", "-o",
        help="New file to create (default: reviews/weekly/YYYY-W##.md). Fails if it exists."
    ),
    config_path: Optional[Path] = typer.Option(
        None, "--config", "-c",
        help="Path to config file (default: auto-discover)"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v",
        help="Verbose output"
    ),
) -> None:
    """Generate weekly review for specified week or date range."""
    # Parse date strings
    start_date_parsed = parse_date_string(start_date)
    end_date_parsed = parse_date_string(end_date)

    # Use the original range's midpoint for the heading and default output path.
    requested_start, week_end = get_date_range(week, start_date_parsed, end_date_parsed)
    midpoint = requested_start + (week_end - requested_start) // 2
    year, week_num, _ = midpoint.isocalendar()

    week_start = _input_start(requested_start, include_last_week)
    date_range = generate_date_range(week_start, week_end)

    if config_path:
        config = Config.from_yaml(config_path.resolve())
    else:
        config = load_config()

    week_string = f"{year:04d}-W{week_num:02d}"
    date_range_str = f"{week_start.strftime('%b %d')}-{week_end.strftime('%b %d')}"

    console.print(f"[bold blue]Weekly Review Generator[/bold blue]")
    console.print(f"Week: [cyan]{week_string}[/cyan] ({date_range_str})")
    console.print(f"Date range: [dim]{week_start} to {week_end}[/dim]")
    console.print(f"Daily notes: [dim]{config.get_daily_notes_dir()}[/dim]")
    console.print(f"Work context: [dim]{config.get_work_context_dir()}[/dim]")
    console.print()

    # Parse files with simple progress messages
    console.print("Parsing daily notes...", style="cyan")
    daily_notes = parse_daily_notes(date_range, config.get_daily_notes_dir())

    console.print("Parsing work context...", style="cyan")
    work_contexts = parse_work_contexts(date_range, config.get_work_context_dir())

    console.print("Extracting content...", style="cyan")
    contents = extract_all_content(daily_notes, work_contexts)

    console.print("Aggregating and deduplicating...", style="cyan")
    review = create_weekly_review(
        contents=contents,
        week_start=week_start,
        week_end=week_end,
        year=year,
        week_number=week_num,
        config=config,
        daily_notes_count=len(daily_notes),
        work_contexts_count=len(work_contexts)
    )

    # Show summary
    console.print()
    table = Table(title="Summary", show_header=True)
    table.add_column("Metric", style="cyan")
    table.add_column("Count", justify="right")

    table.add_row("Days with entries", f"{review.days_with_entries}/{review.total_days}")
    table.add_row("Completed tasks", str(len(review.completed_tasks)))
    table.add_row("Open tasks", str(len(review.open_tasks)))
    table.add_row("Unique people", str(len(review.people)))
    table.add_row("Meetings", str(len(review.meetings)))
    table.add_row("Decisions", str(len(review.decisions)))
    table.add_row("Projects", str(len(review.projects)))

    if review.carry_overs_high:
        table.add_row("High priority carry-overs", str(len(review.carry_overs_high)), style="red")
    if review.carry_overs_medium:
        table.add_row("Medium priority carry-overs", str(len(review.carry_overs_medium)), style="yellow")

    console.print(table)
    console.print()

    if dry_run:
        console.print("[dim]--- Preview (dry run) ---[/dim]")

    try:
        output_file = write_weekly_review(review, config, output_path, dry_run)
    except FileExistsError as exc:
        typer.echo(
            f"Already exists: {exc.filename}. Use --output with a new filename "
            "or --dry-run to preview without writing.",
            err=True,
        )
        raise typer.Exit(code=1) from exc

    if dry_run:
        console.print("[dim]--- End preview ---[/dim]")
    else:
        console.print("[bold green][OK] Generated weekly review[/bold green]")
        console.print(f"[green]Output written to:[/green] {output_file}")
        console.print()
        console.print("[dim]Next steps:[/dim]")
        console.print("  1. Review the generated markdown")
        console.print("  2. Add any missing context")
        console.print("  3. Update project pages with progress")
        console.print("  4. Carry over high priority tasks")


@app.command()
def config(
    init: bool = typer.Option(
        False, "--init",
        help="Create a new config file in current directory"
    ),
    show: bool = typer.Option(
        False, "--show", "-s",
        help="Show current configuration"
    ),
) -> None:
    """Manage configuration."""
    if init:
        from weekly_review.config import init_config
        config_path = init_config(Path("weekly-review.yaml"))
        console.print(f"[green]Created config file:[/green] {config_path}")
        return

    # Load and show current config
    cfg = load_config()

    if show:
        console.print("[bold]Current Configuration:[/bold]")
        console.print(f"  Knowledge graph root: [cyan]{cfg.knowledge_graph_root}[/cyan]")
        console.print(f"  Daily notes path: [cyan]{cfg.daily_notes_path}[/cyan]")
        console.print(f"  Work context path: [cyan]{cfg.work_context_path}[/cyan]")
        console.print(f"  Output path: [cyan]{cfg.output_path}[/cyan]")
        console.print(f"  Fuzzy threshold: [cyan]{cfg.fuzzy_threshold}[/cyan]")
        console.print(f"  Template: [cyan]{cfg.template}[/cyan]")
    else:
        console.print("[dim]Use --show to display configuration or --init to create a new config file[/dim]")


@app.command()
def preview(
    week: Optional[str] = typer.Argument(None, help="Week to preview (e.g., '2026-W16')"),
) -> None:
    """Quick preview of what would be generated (alias for generate --dry-run)."""
    # Direct calls must supply values instead of Typer's option declarations.
    generate(
        week=week,
        start_date=None,
        end_date=None,
        include_last_week=False,
        dry_run=True,
        output_path=None,
        config_path=None,
        verbose=False,
    )


def main():
    """Entry point for the CLI."""
    app()


if __name__ == "__main__":
    main()
