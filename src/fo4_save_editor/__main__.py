"""CLI entry point for the Fallout 4 Save Editor."""

from __future__ import annotations

import argparse
import os
import struct
import sys
from datetime import datetime, timedelta
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.prompt import Prompt, Confirm, IntPrompt

from .parser import FO4SaveParser, FO4ParseError
from .plugin_detector import classify_plugins, get_mod_plugin_indices, is_vanilla_plugin
from .cleaner import analyze_mod_forms, clean_save
from .writer import FO4SaveWriter

console = Console()

# Standard FO4 saves folder on Windows
DEFAULT_SAVES_DIR = Path.home() / "Documents" / "My Games" / "Fallout4" / "Saves"


def print_banner() -> None:
    console.print(Panel.fit(
        "[bold cyan]Fallout 4 Save Editor[/bold cyan]\n"
        "[dim]Remove mod items and objects from save files[/dim]",
        border_style="cyan",
    ))


def filetime_to_datetime(ft: int) -> datetime | None:
    """Convert Windows FILETIME (100ns intervals since 1601-01-01) to datetime."""
    if ft <= 0:
        return None
    try:
        EPOCH_DIFF = 116444736000000000  # 100ns intervals between 1601 and 1970
        timestamp = (ft - EPOCH_DIFF) / 10_000_000
        return datetime.fromtimestamp(timestamp)
    except (OSError, ValueError, OverflowError):
        return None


def find_saves_dir() -> Path | None:
    """Try to find the Fallout 4 saves directory."""
    # Standard location
    if DEFAULT_SAVES_DIR.exists():
        return DEFAULT_SAVES_DIR

    # Try OneDrive-redirected Documents
    onedrive = os.environ.get("OneDrive", "")
    if onedrive:
        alt = Path(onedrive) / "Documents" / "My Games" / "Fallout4" / "Saves"
        if alt.exists():
            return alt

    # Try USERPROFILE
    userprofile = os.environ.get("USERPROFILE", "")
    if userprofile:
        alt = Path(userprofile) / "Documents" / "My Games" / "Fallout4" / "Saves"
        if alt.exists():
            return alt

    return None


def list_save_files(saves_dir: Path) -> list[Path]:
    """List all .fos files in the saves directory, sorted by modification time (newest first)."""
    fos_files = list(saves_dir.glob("*.fos"))
    fos_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return fos_files


def quick_parse_save(path: Path) -> dict | None:
    """Quickly parse just the header of a save file for display purposes."""
    try:
        parser = FO4SaveParser.from_file(path)
        save = parser.parse_header_only()
        h = save.header

        save_dt = filetime_to_datetime(h.file_time)
        date_str = save_dt.strftime("%Y-%m-%d %H:%M") if save_dt else "?"

        # Determine save type from filename
        fname = path.stem.lower()
        if fname.startswith("autosave"):
            save_type = "Auto"
        elif fname.startswith("quicksave"):
            save_type = "Quick"
        else:
            save_type = "Manual"

        return {
            "path": path,
            "player_name": h.player_name,
            "level": h.player_level,
            "location": h.player_location,
            "play_time": h.play_time.split(".0 days")[0] if ".0 days" in h.play_time else h.play_time,
            "date": date_str,
            "save_type": save_type,
            "size_mb": path.stat().st_size / (1024 * 1024),
            "plugins": len(save.plugins),
            "plugins2": len(save.plugins2),
        }
    except Exception:
        return None


def select_save_file(saves_dir: Path) -> Path | None:
    """Show an interactive save file selector."""
    console.print(f"Saves folder: [cyan]{saves_dir}[/cyan]\n")

    fos_files = list_save_files(saves_dir)
    if not fos_files:
        console.print("[red]No .fos save files found![/red]")
        return None

    # Quick-parse headers for display (limit to 20 most recent)
    display_limit = 20
    saves_info: list[dict] = []

    with console.status("[dim]Reading save files...[/dim]"):
        for path in fos_files[:display_limit]:
            info = quick_parse_save(path)
            if info:
                saves_info.append(info)

    if not saves_info:
        console.print("[red]Could not parse any save files![/red]")
        return None

    # Display table
    table = Table(title="Your Fallout 4 Saves", border_style="cyan", show_lines=False)
    table.add_column("#", style="bold cyan", width=4, justify="right")
    table.add_column("Type", style="dim", width=6)
    table.add_column("Player", style="bold", width=12)
    table.add_column("Lv", justify="right", width=4)
    table.add_column("Location", style="yellow", max_width=28)
    table.add_column("Play Time", style="dim", width=14)
    table.add_column("Date", style="dim", width=16)
    table.add_column("Size", justify="right", style="dim", width=8)
    table.add_column("Plugins", justify="right", style="dim", width=7)

    for i, info in enumerate(saves_info, 1):
        type_style = {"Auto": "yellow", "Quick": "green", "Manual": "cyan"}.get(info["save_type"], "white")
        table.add_row(
            str(i),
            f"[{type_style}]{info['save_type']}[/{type_style}]",
            info["player_name"],
            str(info["level"]),
            info["location"],
            info["play_time"],
            info["date"],
            f"{info['size_mb']:.1f} MB",
            str(info["plugins"] + info["plugins2"]),
        )

    console.print(table)

    if len(fos_files) > display_limit:
        console.print(f"[dim]  Showing {display_limit} of {len(fos_files)} saves (most recent first)[/dim]")

    console.print()

    # Let user pick
    while True:
        choice = Prompt.ask(
            "Select a save file (number) or [cyan]q[/cyan] to quit",
            default="1",
        )
        if choice.lower() == "q":
            return None
        try:
            idx = int(choice)
            if 1 <= idx <= len(saves_info):
                selected = saves_info[idx - 1]
                console.print(
                    f"\nSelected: [bold]{selected['player_name']}[/bold] "
                    f"Lv{selected['level']} at [yellow]{selected['location']}[/yellow]"
                )
                return selected["path"]
            else:
                console.print(f"[red]Please enter a number between 1 and {len(saves_info)}[/red]")
        except ValueError:
            console.print("[red]Please enter a valid number[/red]")


def print_save_info(save) -> None:
    """Display basic save file information."""
    h = save.header
    table = Table(title="Save File Info", show_header=False, border_style="blue")
    table.add_column("Field", style="bold")
    table.add_column("Value")
    table.add_row("Player", f"{h.player_name} (Level {h.player_level})")
    table.add_row("Location", h.player_location)
    table.add_row("Play Time", h.play_time)
    table.add_row("Race", h.player_race)
    table.add_row("Gender", "Male" if h.player_gender == 0 else "Female")
    table.add_row("Save Version", str(h.save_version))
    table.add_row("Save Number", str(h.save_number))
    table.add_row("Game Version", save.game_version)
    table.add_row("Total Plugins", str(len(save.plugins)))
    table.add_row("Light Plugins", str(len(save.plugins2)))
    table.add_row("Change Forms", str(len(save.change_forms)))
    console.print(table)
    console.print()


def print_plugin_list(save) -> None:
    """Display classified plugin list."""
    vanilla, mods = classify_plugins(save.plugins)

    # Vanilla plugins
    table = Table(title="Vanilla / Official Plugins", border_style="green")
    table.add_column("#", style="dim", width=4)
    table.add_column("Plugin", style="green")
    for idx, name in vanilla:
        table.add_row(str(idx), name)
    console.print(table)
    console.print()

    # Mod plugins
    if mods:
        table = Table(title="Mod Plugins (detected)", border_style="yellow")
        table.add_column("#", style="dim", width=4)
        table.add_column("Sel", width=4)
        table.add_column("Plugin", style="yellow")
        for i, (idx, name) in enumerate(mods, 1):
            table.add_row(str(idx), f"[{i}]", name)
        console.print(table)
    else:
        console.print("[green]No mod plugins detected![/green]")

    console.print()

    # Light plugins (plugin2)
    if save.plugins2:
        table = Table(title="Light Plugins (plugin2 section)", border_style="magenta")
        table.add_column("#", style="dim", width=4)
        table.add_column("Plugin", style="magenta")
        table.add_column("Type", style="dim")
        for i, name in enumerate(save.plugins2):
            ptype = "Official" if is_vanilla_plugin(name) else "Mod"
            style = "green" if ptype == "Official" else "yellow"
            table.add_row(str(i), name, f"[{style}]{ptype}[/{style}]")
        console.print(table)
        console.print()


def print_mod_analysis(save, mod_indices: set[int]) -> None:
    """Analyze and display mod-related change forms."""
    analysis = analyze_mod_forms(save, mod_indices)

    if not analysis:
        console.print("[green]No change forms found for mod plugins.[/green]")
        return

    for plugin_name, form_counts in sorted(analysis.items()):
        table = Table(title=f"[yellow]{plugin_name}[/yellow]", border_style="yellow")
        table.add_column("Form Type", style="bold")
        table.add_column("Count", justify="right")
        total = 0
        for form_type, count in sorted(form_counts.items(), key=lambda x: -x[1]):
            table.add_row(form_type, str(count))
            total += count
        table.add_row("[bold]TOTAL[/bold]", f"[bold]{total}[/bold]")
        console.print(table)
        console.print()


def select_mods_to_remove(
    mods: list[tuple[int, str]],
) -> set[int]:
    """Interactive selection of which mods to remove."""
    console.print("[bold]Which mods do you want to remove?[/bold]")
    console.print("  [cyan]all[/cyan]   - Remove all mod change forms")
    console.print("  [cyan]1,3,5[/cyan] - Remove specific mods by selection number")
    console.print("  [cyan]none[/cyan]  - Cancel")
    console.print()

    choice = Prompt.ask("Select mods to remove", default="all")

    if choice.lower() == "none":
        return set()
    elif choice.lower() == "all":
        return {idx for idx, _ in mods}
    else:
        selected: set[int] = set()
        try:
            for num_str in choice.split(","):
                num = int(num_str.strip())
                if 1 <= num <= len(mods):
                    selected.add(mods[num - 1][0])  # Convert selection num to plugin index
                else:
                    console.print(f"[red]Invalid selection: {num}[/red]")
        except ValueError:
            console.print("[red]Invalid input. Use numbers separated by commas.[/red]")
            return select_mods_to_remove(mods)

        return selected


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fallout 4 Save Editor - Remove mod items from save files",
    )
    parser.add_argument(
        "save_file",
        type=Path,
        nargs="?",
        default=None,
        help="Path to the Fallout 4 save file (.fos). "
             "If omitted, shows an interactive save picker.",
    )
    parser.add_argument(
        "-d", "--saves-dir",
        type=Path,
        default=None,
        help="Custom saves directory (default: auto-detect)",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        default=None,
        help="Output path for cleaned save (default: <original>_clean.fos)",
    )
    parser.add_argument(
        "--analyze-only",
        action="store_true",
        help="Only analyze the save file, don't make changes",
    )
    parser.add_argument(
        "--remove-all-mods",
        action="store_true",
        help="Remove all mod change forms without interactive selection",
    )
    parser.add_argument(
        "--remove-plugins",
        action="store_true",
        help="Also remove mod plugins from the plugin list (risky, may cause issues)",
    )

    args = parser.parse_args()

    print_banner()

    # Determine save file path
    save_path: Path | None = args.save_file

    if save_path is None:
        # Interactive save picker
        saves_dir = args.saves_dir or find_saves_dir()
        if saves_dir is None:
            console.print(
                "[red]Could not find Fallout 4 saves folder.[/red]\n"
                "Use [cyan]--saves-dir[/cyan] to specify the path, or pass a save file directly."
            )
            sys.exit(1)

        save_path = select_save_file(saves_dir)
        if save_path is None:
            sys.exit(0)
        console.print()

    if not save_path.exists():
        console.print(f"[red]Error: File not found: {save_path}[/red]")
        sys.exit(1)

    # Full parse
    console.print(f"Loading save file: [cyan]{save_path.name}[/cyan]")
    console.print()

    try:
        with console.status("[dim]Parsing save file...[/dim]"):
            parser_obj = FO4SaveParser.from_file(save_path)
            save = parser_obj.parse()
    except FO4ParseError as e:
        console.print(f"[red]Error parsing save file: {e}[/red]")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Unexpected error: {e}[/red]")
        sys.exit(1)

    # Display save info
    print_save_info(save)

    # Classify plugins
    vanilla, mods = classify_plugins(save.plugins)
    print_plugin_list(save)

    # Get mod plugin indices
    mod_indices = get_mod_plugin_indices(save.plugins)

    if not mod_indices:
        console.print("[green]No mod plugins found in this save. Nothing to clean![/green]")
        sys.exit(0)

    # Show change form analysis
    console.print(Panel("[bold]Change Form Analysis by Mod[/bold]", border_style="yellow"))
    print_mod_analysis(save, mod_indices)

    # Statistics
    total_cf = len(save.change_forms)
    mod_cf = sum(1 for cf in save.change_forms if cf.plugin_index in mod_indices)
    vanilla_cf = total_cf - mod_cf

    console.print(f"Total change forms: [bold]{total_cf}[/bold]")
    console.print(f"  Vanilla/Official: [green]{vanilla_cf}[/green]")
    console.print(f"  From mods:        [yellow]{mod_cf}[/yellow]")

    # Count by RefID type
    type_counts: dict[str, int] = {}
    for cf in save.change_forms:
        t = cf.ref_id_type.name
        type_counts[t] = type_counts.get(t, 0) + 1
    console.print("\nRefID Type Distribution:")
    for t, c in sorted(type_counts.items()):
        console.print(f"  {t}: {c}")
    console.print()

    if args.analyze_only:
        console.print("[dim]Analyze-only mode, no changes made.[/dim]")
        sys.exit(0)

    # Select mods to remove
    if args.remove_all_mods:
        selected_indices = mod_indices
        console.print("[yellow]Removing ALL mod change forms (--remove-all-mods)[/yellow]")
    else:
        selected_indices = select_mods_to_remove(mods)

    if not selected_indices:
        console.print("[dim]No mods selected. Exiting.[/dim]")
        sys.exit(0)

    # Confirm
    selected_names = [save.plugins[i] for i in sorted(selected_indices) if i < len(save.plugins)]
    console.print("\n[bold]Will remove change forms from:[/bold]")
    for name in selected_names:
        console.print(f"  [yellow]- {name}[/yellow]")

    if not Confirm.ask("\nProceed with cleaning?", default=True):
        console.print("[dim]Cancelled.[/dim]")
        sys.exit(0)

    # Clean the save
    console.print("\n[bold]Cleaning save file...[/bold]")
    report = clean_save(save, selected_indices, remove_plugins_from_list=args.remove_plugins)

    # Write output
    output_path = args.output
    if output_path is None:
        output_path = save_path.with_stem(save_path.stem + "_clean")

    console.print(f"Writing cleaned save to: [cyan]{output_path.name}[/cyan]")
    writer = FO4SaveWriter(save)
    writer.write(output_path)

    # Report
    console.print()
    result_table = Table(title="Cleaning Report", border_style="green")
    result_table.add_column("Metric", style="bold")
    result_table.add_column("Value", justify="right")
    result_table.add_row("Change forms removed", f"[red]{report.total_forms_removed}[/red]")
    result_table.add_row("Change forms kept", f"[green]{report.total_forms_kept}[/green]")
    result_table.add_row("Papyrus scripts cleaned",
                         f"[red]{report.papyrus_instances_cleaned}[/red] / {report.papyrus_total_instances}")
    result_table.add_row("Plugins cleaned", str(len(report.plugins_cleaned)))
    result_table.add_row("Output file", str(output_path.name))

    original_size = save_path.stat().st_size
    new_size = output_path.stat().st_size
    saved = original_size - new_size
    result_table.add_row("Original size", f"{original_size:,} bytes")
    result_table.add_row("New size", f"{new_size:,} bytes")
    result_table.add_row("Space saved", f"{saved:,} bytes ({saved/original_size*100:.1f}%)")
    console.print(result_table)

    console.print()
    console.print("[bold green]Done![/bold green] Your cleaned save is ready.")
    if report.papyrus_instances_cleaned > 0:
        console.print(
            f"\n[dim]Papyrus: {report.papyrus_instances_cleaned} script instances "
            f"that referenced removed mods were marked as unattached.\n"
            f"The game will garbage-collect these on next load.[/dim]"
        )


if __name__ == "__main__":
    main()
