# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import os
import sys
from typing import Optional

import typer
from typer.core import TyperGroup
from typing_extensions import Annotated

from colab_cli import accounts
from colab_cli.options import AuthProvider
from colab_cli.common import state, setup_logging
from colab_cli.commands import (
    account,
    session,
    execution,
    files,
    automation,
    run,
    ssh,
    utility,
    usage,
)


class AlphabeticalGroup(TyperGroup):
    """A `TyperGroup` that lists subcommands alphabetically in `--help` output.

    Subcommands are registered in functional groups (session, execution, files,
    automation, utility), but users discovering the CLI via `colab --help` /
    `colab help` benefit from a deterministic, alphabetical listing.
    """

    def list_commands(self, ctx: typer.Context) -> list[str]:
        return sorted(super().list_commands(ctx))

    def resolve_command(self, ctx: typer.Context, args: list[str]):
        """Identify direct help requests before the group callback checks for updates."""
        name, command, remaining = super().resolve_command(ctx, args)
        ctx.meta["colab.help_only"] = (
            len(remaining) == 1 and remaining[0] in ctx.help_option_names
        )
        return name, command, remaining


app = typer.Typer(
    help="Colab CLI",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
    cls=AlphabeticalGroup,
)


@app.callback()
def callback(
    ctx: typer.Context,
    account_name: Annotated[
        Optional[str],
        typer.Option(
            "--account",
            help="Use an email or alias for one command. See 'colab account list'.",
        ),
    ] = None,
    client_oauth_config: Annotated[
        str,
        typer.Option(
            "-c", "--client-oauth-config", help="Path to client OAuth config JSON file"
        ),
    ] = os.path.expanduser("~/.colab-cli-oauth-config.json"),
    config: Annotated[
        Optional[str],
        typer.Option(
            "--config",
            help="Path to the session file (default: sessions.json in the CLI data directory)",
        ),
    ] = None,
    logtostderr: Annotated[
        bool, typer.Option("--logtostderr", help="Log all output to stderr")
    ] = False,
    auth: Annotated[
        AuthProvider,
        typer.Option(
            "--auth",
            help=(
                "Authentication strategy to use: 'oauth2' (public InstalledAppFlow),"
                " or 'adc' (Application Default Credentials)."
            ),
            case_sensitive=False,
        ),
    ] = AuthProvider.OAUTH2,
    public_api: Annotated[
        Optional[bool],
        typer.Option(
            "--public-api/--no-public-api",
            envvar="COLAB_CLI_PUBLIC_API",
            help="Use the Colab Public API (colaboratory.googleapis.com) instead of the legacy tunnel API.",
        ),
    ] = None,
):
    """
    Colab CLI global configuration.
    """
    try:
        profile = accounts.resolve(account_name)
        if config:
            accounts.check_session_file(profile, config)
        if auth == AuthProvider.ADC and (
            profile.key
            or (account_name and account_name.lower() != accounts.DEFAULT.name)
        ):
            raise accounts.AccountError(
                "Named accounts use OAuth. For ADC, use '--account default --auth adc'."
            )
    except (accounts.AccountError, OSError, UnicodeError) as exc:
        typer.echo(f"[colab] {exc}", err=True)
        raise typer.Exit(2) from exc
    ctx.with_resource(accounts.bind(profile))
    state.select_account()
    state.client_oauth_config = client_oauth_config
    state.config_path = config
    state.logtostderr = logtostderr
    state.auth_provider = auth
    state.use_public_api = public_api
    if ctx.invoked_subcommand == "account":
        return
    ctx.call_on_close(setup_logging(logtostderr))

    # Daily fetch + cached banner on every invocation.
    #
    # Suppress the banner for short-lived informational subcommands so their
    # output stays clean and machine-parseable:
    #   - `update`: runs its own check + announce; would duplicate the banner.
    #   - `version`, `log`, `pay`, `help`, `url`: pure-display commands whose
    #     output users routinely pipe / scrape (e.g. `colab url -s s1 | xclip`);
    #     a stochastic upgrade banner injected once a day would corrupt those
    #     pipelines.
    #   - `whoami`: developer-only debugging tool; banner would obscure the
    #     auth/scope info the user invoked it to see.
    #   - `ssh` when stdout is not a terminal: piped `-- CMD` output and the
    #     ProxyCommand's ssh byte stream must stay byte-exact.
    _AUTO_UPDATE_SUPPRESSED = {
        "update",
        "version",
        "log",
        "logout",
        "pay",
        "help",
        "url",
        "whoami",
        "test-public-api",
        "readme",
        "README",
        "skill",
        "SKILL",
    }
    subcommand = ctx.invoked_subcommand
    piped_ssh = subcommand == "ssh" and not execution.is_stdout_tty()
    if (
        subcommand not in _AUTO_UPDATE_SUPPRESSED
        and not piped_ssh
        and not ctx.meta.get("colab.help_only")
    ):
        from colab_cli import auto_update

        auto_update.run_background_check()


@app.command(name="help")
def help_command(
    ctx: typer.Context,
    command: Annotated[
        Optional[str], typer.Argument(help="Command to show help for")
    ] = None,
):
    """
    Show help for a command.
    """
    if not command:
        typer.echo(ctx.parent.get_help())
        return

    group = ctx.parent.command
    cmd = group.get_command(ctx, command)
    if cmd is None:
        typer.echo(f"No such command '{command}'.", err=True)
        raise typer.Exit(code=2)

    with typer.Context(cmd, info_name=command, parent=ctx.parent) as cmd_ctx:
        typer.echo(cmd.get_help(cmd_ctx))


# Register subcommands
app.add_typer(account.app, name="account")
session.register(app)
execution.register(app)
files.register(app)
automation.register(app)
run.register(app)
ssh.register(app)
utility.register(app)
usage.register(app)


def main():
    if sys.platform == "win32" and not os.environ.get("PYTHONIOENCODING"):
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure") and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors=stream.errors)
    app()


if __name__ == "__main__":
    main()
