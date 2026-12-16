# SPDX-License-Identifier: Apache-2.0
"""Sign in with Google and select local profiles by email or alias."""

from typing import Annotated

import typer

from colab_cli import accounts
from colab_cli.options import AuthProvider


app = typer.Typer(help="Sign in and switch Google accounts by email or alias.")


def _show():
    index = accounts.load()
    for profile in sorted(
        index.profiles.values(), key=lambda p: (bool(p.key), p.label)
    ):
        marker = "*" if profile.name == accounts.current().name else " "
        typer.echo(f"{marker} {index.describe(profile)}")


@app.callback(invoke_without_command=True)
def account(ctx: typer.Context):
    """List emails and aliases. The asterisk marks the selected account."""
    if ctx.invoked_subcommand is None:
        _show()


@app.command(name="list")
def list_accounts():
    """List accounts without connecting to Google."""
    _show()


@app.command()
def current():
    """Show the selected email or the name of an unlinked profile."""
    typer.echo(accounts.current().label)


def _switch(name: str, create: bool):
    try:
        profile = accounts.activate(name, create=create)
    except (accounts.AccountError, OSError) as exc:
        typer.echo(f"[colab] {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Selected account '{profile.label}'.")
    if create:
        typer.echo("Run 'colab sessions' to choose your Google account and sign in.")


def _sign_in(*, sync_existing: bool, name: str | None = None):
    from colab_cli.common import state

    if state.auth_provider != AuthProvider.OAUTH2:
        typer.echo(
            "[colab] Account sign-in requires OAuth. Omit '--auth adc'.", err=True
        )
        raise typer.Exit(2)
    try:
        target = accounts.resolve(name) if name is not None else accounts.current()
    except (accounts.AccountError, OSError) as exc:
        typer.echo(f"[colab] {exc}", err=True)
        raise typer.Exit(2) from exc

    from colab_cli import auth

    try:
        if sync_existing:
            profile = auth.sync_account(state.client_oauth_config, target)
            typer.echo(f"Linked account '{profile.label}'.")
        else:
            profile = auth.login_account(state.client_oauth_config)
            typer.echo(f"Selected account '{profile.label}'.")
    except accounts.AccountError as exc:
        typer.echo(f"[colab] {exc}", err=True)
        raise typer.Exit(1) from exc
    except EOFError as exc:
        raise typer.Abort() from exc
    except Exception as exc:
        typer.echo(
            "[colab] Google sign-in failed. Check the OAuth configuration and try again.",
            err=True,
        )
        raise typer.Exit(1) from exc


@app.command()
def add(
    name: Annotated[str | None, typer.Argument(help="Optional local alias")] = None,
):
    """Sign in now. With an alias, create a profile and sign in on first use."""
    if name is None:
        _sign_in(sync_existing=False)
    else:
        _switch(name, create=True)


@app.command()
def login():
    """Choose a Google account and select it by its verified email."""
    _sign_in(sync_existing=False)


@app.command()
def sync(name: Annotated[str | None, typer.Argument(help="Email or alias")] = None):
    """Get the email for an existing profile. Defaults to the selected profile."""
    _sign_in(sync_existing=True, name=name)


@app.command()
def alias(account: str, name: str):
    """Add a local alias to an account without switching to it."""
    try:
        profile = accounts.add_alias(account, name)
    except (accounts.AccountError, OSError) as exc:
        typer.echo(f"[colab] {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"Added alias '{name.lower()}' for '{profile.label}'.")


@app.command(name="use", hidden=True)
@app.command()
def switch(name: str):
    """Select an account by email or alias for subsequent commands."""
    _switch(name, create=False)
