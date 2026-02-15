#!/usr/bin/env python3
"""
CAMS Admin CLI
==============
Internal command-line tool for administrative operations.

This tool bypasses the FastAPI layer and directly uses services and models.
It's designed for quick admin tasks without needing to start the web server.

Usage:
    python admin_cli.py --help
    python admin_cli.py org create "Tech Club"
    python admin_cli.py org list
    python admin_cli.py president assign --org-id 1 --student-email jane@uni.edu
"""
import typer
from rich.console import Console

from app.cli.commands import org, president


# Create main CLI app
app = typer.Typer(
    name="admin",
    help="CAMS Administrative CLI - Internal tool for admin operations",
    add_completion=False,
)
console = Console()


# Register command groups
app.add_typer(org.app, name="org")
app.add_typer(president.app, name="president")


@app.command()
def version():
    """Show CLI version information."""
    console.print("[bold]CAMS Admin CLI[/bold]")
    console.print("Version: 1.0.0")
    console.print("Internal administrative tool")


@app.callback()
def callback():
    """
    CAMS Admin CLI - Internal tool for administrative operations.
    
    This tool provides direct database access for admin tasks.
    Use with caution in production environments.
    """
    pass


if __name__ == "__main__":
    app()
