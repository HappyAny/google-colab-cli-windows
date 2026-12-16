# SPDX-License-Identifier: Apache-2.0
"""Offline commands for local OAuth account names."""

import typer

from colab_cli import accounts


app = typer.Typer(help="List, add or switch Google account profiles.")


def _show():
    _, profiles = accounts.load()
    for name in (accounts.DEFAULT.name, *sorted(profiles)):
        marker = "*" if name == accounts.current().name else " "
        typer.echo(f"{marker} {name}")


@app.callback(invoke_without_command=True)
def account(ctx: typer.Context):
    """List local names. The asterisk marks the selected account."""
    if ctx.invoked_subcommand is None:
        _show()


@app.command(name="list")
def list_accounts():
    """List accounts without connecting to Google."""
    _show()


@app.command()
def current():
    """Print the selected local account name."""
    typer.echo(accounts.current().name)


def _switch(name: str, create: bool):
    try:
        profile = accounts.activate(name, create=create)
    except (accounts.AccountError, OSError) as exc:
        typer.echo(f"[colab] {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Selected account '{profile.name}'.")
    if create:
        typer.echo("Run 'colab sessions' to choose your Google account and sign in.")


@app.command()
def add(name: str):
    """Create and select an account. Sign in on the first cloud request."""
    _switch(name, create=True)


@app.command(name="use", hidden=True)
@app.command()
def switch(name: str):
    """Use an existing account for subsequent commands."""
    _switch(name, create=False)
