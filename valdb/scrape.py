"""Scrape items, recipes and status effects from a running game with RecipeManager.

    python -m valdb.scrape --profile s9 [--baseline] [--close] [--restart]

Starts Valheim with a Gale profile (or reuses a game already running it), enters a throwaway
local world through valheimCLI, runs RM_Items_PrintAll, RM_Recipes_PrintAll and
RM_StatusEffects_PrintAll, and copies the dumps to data/recipemanager/<profile>/ with a
manifest of the mods that were loaded. The dumps hold the values in the running game, so
they include every change mods make at load time.

--baseline also scrapes a vanilla profile (RecipeManager, its dependencies and valheimCLI
only, built under .cache/) into data/recipemanager/vanilla/, then writes
data/recipemanager/<profile>/diff-vs-vanilla.yaml (see valdb.dumpdiff): what the mod set
adds, removes and changes.

Needs valheimCLI built (its repo next to this one, or --cli/--cli-plugin). The plugin DLL is
copied into the profile if missing. Saves touched: one local character and world named
vbscrape. A game running another profile is closed only with --restart.
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import yaml

from . import dumpdiff
from .build import DEFAULT_GAME

ROOT = Path(__file__).resolve().parent.parent
GALE = Path(os.environ.get('APPDATA', '')) / 'com.kesomannen.gale' / 'valheim' / 'profiles'
CLI_REPO = ROOT.parent / 'valheimCLI'
DEFAULT_CLI = CLI_REPO / 'CLI' / 'bin' / 'Release' / 'net9.0' / 'valheim-cli.exe'
DEFAULT_PLUGIN = CLI_REPO / 'bin' / 'Debug' / 'valheimCLI.dll'
OUT = ROOT / 'data' / 'recipemanager'
BASELINE_PROFILE = ROOT / '.cache' / 'vanilla-profile'
# RecipeManager and its dependencies (manifest.json), plus Jotunn's JSON library.
BASELINE_PLUGINS = ('MidnightMods-RecipeManager', 'ValheimModding-Jotunn', 'ValheimModding-YamlDotNet',
                    'ValheimModding-JsonDotNET')
SCRAPE_NAME = 'vbscrape'
SAVES = Path.home() / 'AppData' / 'LocalLow' / 'IronGate' / 'Valheim'
DUMPS = {'RM_Items_PrintAll': 'ObjectDBItems.yaml', 'RM_Recipes_PrintAll': 'ObjectDBRecipes.yaml',
         'RM_StatusEffects_PrintAll': 'ObjectDBStatusEffects.yaml'}


class Cli:
    def __init__(self, exe, log=print):
        self.exe, self.log = Path(exe), log
        if not self.exe.is_file():
            raise FileNotFoundError(f'valheim-cli not found: {self.exe} (build valheimCLI/CLI or pass --cli)')

    def run(self, *args, timeout=120):
        env = dict(os.environ, DOTNET_ROLL_FORWARD='Major')
        result = subprocess.run([str(self.exe), *args], capture_output=True, text=True, env=env,
                                timeout=timeout + 30)
        return (result.stdout + result.stderr).strip()

    def command(self, *args, timeout=300, expect=None):
        out = self.run('--timeout', str(timeout), *args, timeout=timeout)
        if 'ERROR' in out or 'not valid' in out or (expect and expect not in out):
            raise RuntimeError(f'{" ".join(args)} failed: {out}')
        return out

    def wait(self, state, timeout=400):
        out = self.run('wait', '--for', state, '--timeout', f'{timeout}s', timeout=timeout)
        if not out.splitlines() or not out.splitlines()[-1].startswith('OK'):
            raise RuntimeError(f'Game did not reach {state}: {out}')

    def readiness(self):
        out = self.run('--status')
        line = next((l for l in out.splitlines() if l.startswith('readiness ')), '')
        return dict(part.split('=', 1) for part in line.split()[1:])


def running_profile():
    """BepInEx profile folder of the running valheim.exe, '' if running without one, None if not running."""
    query = ("Get-CimInstance Win32_Process -Filter \"Name='valheim.exe'\" | "
             "ForEach-Object { $_.CommandLine }")
    out = subprocess.run(['powershell', '-NoProfile', '-Command', query], capture_output=True, text=True).stdout
    if not out.strip():
        return None
    match = re.search(r'--doorstop-target-assembly\s+"?([^"]+?BepInEx\.Preloader\.dll)', out)
    return Path(match.group(1)).parents[2].resolve() if match else ''


def close_game(cli, log=print):
    if running_profile() is None:
        return
    if cli.readiness().get('inWorld') == 'true':
        cli.command('cli_logout', expect='OK')
        cli.wait('main-menu')
    log('Closing Valheim')
    subprocess.run(['taskkill', '/IM', 'valheim.exe'], capture_output=True)
    for _ in range(60):
        if running_profile() is None:
            return
        time.sleep(1)
    raise RuntimeError('Valheim did not exit within 60 s')


def launch(profile, game_dir, log=print):
    preloader = profile / 'BepInEx' / 'core' / 'BepInEx.Preloader.dll'
    if not preloader.is_file():
        raise FileNotFoundError(f'No BepInEx in profile: {preloader}')
    log(f'Launching Valheim with {profile}')
    subprocess.Popen([str(Path(game_dir) / 'valheim.exe'), '--doorstop-enabled', 'true',
                      '--doorstop-target-assembly', str(preloader), '-console'],
                     cwd=game_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def install_plugin(profile, plugin, log=print):
    target = profile / 'BepInEx' / 'plugins' / 'valheimCLI.dll'
    if not any((profile / 'BepInEx' / 'plugins').rglob('valheimCLI.dll')):
        if not Path(plugin).is_file():
            raise FileNotFoundError(f'valheimCLI plugin not found: {plugin} (build valheimCLI or pass --cli-plugin)')
        log(f'Installing valheimCLI into {profile.name}')
        shutil.copy2(plugin, target)


def build_baseline(source, plugin, log=print):
    """Vanilla profile: the source profile's BepInEx core, RecipeManager and its dependencies only."""
    plugins = BASELINE_PROFILE / 'BepInEx' / 'plugins'
    if BASELINE_PROFILE.exists():
        shutil.rmtree(BASELINE_PROFILE / 'BepInEx' / 'core', ignore_errors=True)
        shutil.rmtree(plugins, ignore_errors=True)
    log(f'Building vanilla profile in {BASELINE_PROFILE}')
    shutil.copytree(source / 'BepInEx' / 'core', BASELINE_PROFILE / 'BepInEx' / 'core')
    for name in BASELINE_PLUGINS:
        shutil.copytree(source / 'BepInEx' / 'plugins' / name, plugins / name)
    shutil.copy2(plugin, plugins / 'valheimCLI.dll')
    return BASELINE_PROFILE


def loaded_plugins(profile):
    """[name version (guid)] lines BepInEx logged on the last start of this profile."""
    log = profile / 'BepInEx' / 'LogOutput.log'
    text = log.read_text(encoding='utf-8', errors='replace') if log.is_file() else ''
    return re.findall(r'Loading \[(.+?)\] \((.+?)\)', text)


def scrape(cli, profile, label, game_dir=DEFAULT_GAME, restart=False, log=print):
    profile = Path(profile).resolve()
    running = running_profile()
    if running is not None and running != profile:
        if not restart:
            raise RuntimeError(f'Valheim is running with {running or "no BepInEx profile"}; '
                               'close it or pass --restart')
        close_game(cli, log)
        running = None
    if running is None:
        launch(profile, game_dir, log)
    cli.wait('terminal')
    state = cli.readiness()
    if state.get('localPlayer') != 'true':
        cli.wait('main-menu')
        exists = (SAVES / 'characters_local' / f'{SCRAPE_NAME}.fch').is_file()
        cli.command(*(('cli_select_character', SCRAPE_NAME) if exists else
                      ('cli_create_character', SCRAPE_NAME, '--local')), expect='OK')
        cli.command('cli_start_local_world', SCRAPE_NAME, expect='OK')
        cli.wait('local-player')
    if 'Dev commands: False' in cli.command('devcommands'):  # a toggle: turn it back on
        cli.command('devcommands')
    target = OUT / label
    target.mkdir(parents=True, exist_ok=True)
    source = profile / 'BepInEx' / 'config' / 'RecipeManager'
    counts = {}
    for command, name in DUMPS.items():
        out = cli.command(command, expect='Dumped')
        counts[name] = int(re.search(r'Dumped (\d+)', out).group(1))
        shutil.copy2(source / name, target / name)
        log(f'{label}: {counts[name]} entries -> {target / name}')
    manifest = {'profile': profile.name, 'scraped_at': datetime.datetime.now().isoformat(timespec='seconds'),
                'game_dir': str(game_dir), 'counts': counts,
                'plugins': [f'{name} ({guid})' for name, guid in loaded_plugins(profile)]}
    (target / 'manifest.yaml').write_text(yaml.safe_dump(manifest, sort_keys=False), encoding='utf-8')
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', required=True, help='Gale profile name, or a profile folder path')
    parser.add_argument('--baseline', action='store_true', help='Also scrape a vanilla profile and diff against it')
    parser.add_argument('--close', action='store_true', help='Close Valheim when done')
    parser.add_argument('--restart', action='store_true', help='Close a game running another profile')
    parser.add_argument('--game', type=Path, default=DEFAULT_GAME)
    parser.add_argument('--cli', type=Path, default=DEFAULT_CLI)
    parser.add_argument('--cli-plugin', type=Path, default=DEFAULT_PLUGIN)
    args = parser.parse_args(argv)
    profile = Path(args.profile) if Path(args.profile).is_dir() else GALE / args.profile
    try:
        cli = Cli(args.cli)
        install_plugin(profile, args.cli_plugin)
        target = scrape(cli, profile, profile.name, args.game, args.restart)
        if args.baseline:
            vanilla = build_baseline(profile, args.cli_plugin)
            base = scrape(cli, vanilla, 'vanilla', args.game, restart=True)
            result = dumpdiff.diff_dirs(base, target)
            (target / 'diff-vs-vanilla.yaml').write_text(yaml.safe_dump(result, sort_keys=False, width=120),
                                                         encoding='utf-8')
            print(dumpdiff.summary(result))
        if args.close:
            close_game(cli)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
