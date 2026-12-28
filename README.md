# Minecraft Server Manager

A Python 3.12 CLI for Ubuntu 24.04. One GNU Screen session named `minecraft` runs one profile at a time. All paths resolve from the checkout root, deployed at `/opt/minecraft-manager`.

| Path | Contents | Git |
| --- | --- | --- |
| `profiles/NAME/` | profile.json and optional .mrpack | Tracked |
| `src/`, `tests/` | Manager and tests | Tracked |
| `servers/NAME/` | Worlds, mods, logs, configuration, launcher and installed snapshot in manager/ | Ignored |
| `backups/` | Archives and previous installations | Ignored |
| `active-profile.txt` | Selected profile | Ignored |

Keep servers and backups on the same filesystem for directory renames. Keep runtime paths out of upstream commits. Never clean the checkout or replace it without saving the runtime data.

## Deploy and test

Use a disposable VPS or clean test VM first. Keep the old installation, world and downloaded backup intact. This software does not import the files directly under `/srv/minecraft`. **Stop the legacy service separately before testing.** An existing Screen session named minecraft belonging to the same account will be treated as managed, including by `mc stop`. Do not run another launcher alongside this one.

Use the existing minecraft user and group. Install Python 3.12, Git, sudo, GNU Screen, util-linux (flock), the desired JDKs and mrpack-install 0.23.1. Ensure minecraft can execute the installer via sudo's PATH. No pip installation is needed. The wrapper expects a source checkout at the fixed path below.

```sh
sudo install -d -o minecraft -g minecraft /opt/minecraft-manager
sudo -Hu minecraft git clone YOUR_REPOSITORY_URL /opt/minecraft-manager
cd /opt/minecraft-manager
# Review setup.sh before running it as root
sudo sh setup.sh
type -a mc
mc profiles
mc install vanilla
mc profile vanilla
mc status
mc start
```

Setup can be rerun. It sets the two runtime directories to minecraft:minecraft with mode 0750, checks write access and installs a wrapper that drops privileges before loading Python. It leaves existing contents and the account intact and refuses to replace an unrelated /usr/local/bin/mc. Resolve old aliases and command conflicts separately. The operator needs permission to sudo as minecraft, or can log in as that account. Only use trusted repositories, packs and mods. All profiles share one Unix account and can access each other's files and backups. Keep independent off-host backups and avoid storing write credentials on the VPS.

The first launch may exit to generate eula.txt. Review the Minecraft EULA yourself. If you agree, edit that file in the installed profile and run `mc start` again. The manager never accepts it. Confirm readiness in `mc logs` (Ctrl-C exits the viewer). Use `mc console` to attach and Ctrl-A then D to detach. Startup checks the session after one second, not game readiness.

## Profiles and operations

Copy the vanilla example to a new directory under profiles, or put a local pack alongside a profile.json like this one.

```json
{
  "type": "modpack",
  "modpack": "modpack.mrpack",
  "memory": {"min": "1G", "max": "4G"},
  "port": 25565,
  "javaVersion": 21
}
```

Omit javaVersion for automatic selection. Use simple names beginning with a letter or digit and containing only letters, digits, dots, underscores and hyphens. Use numeric Minecraft releases, a single loader in the Modrinth index, and a simple directory name for level-name. Use M or G for heap sizes. Leave headroom for native memory and Ubuntu on the 8 GB VPS.

* `mc profiles` lists definitions and installations. `mc install NAME` creates a fresh installation. `mc profile NAME` selects an installed profile. Both require a stopped session.
* `mc status` reports the selected installation and Screen state. `mc stop` sends save-all flush, waits five seconds, then sends stop and waits up to 60 seconds. Investigate timeouts manually. `mc restart` stops before starting.
* Commit a replacement .mrpack and any profile edits upstream. Run `mc update` and check `mc logs`. Under one manager lock, update pulls with `git pull --ff-only`, loads the synchronized code in a fresh interpreter, validates the active installation and definition, and gracefully stops a running session. It restarts only a previously running server after the published snapshot and launcher pass validation. Use `mc sync` for just the pull without touching the running server. Use a fresh profile to change loader families. Avoid downgrading worlds.
* Updates back up the entire active directory, copy the installation including packstate.json to staging, and rerun mrpack-install there. Worlds, player lists, EULA and server.properties are kept separate and restored before publication. The profile port overrides server-port. Conflicting protected pack files abort publication. Review mod-specific data paths before updates.
* The [installer guide](https://github.com/nothub/mrpack-install/blob/v0.23.1/USAGE.md#a-stable-start-command) documents named launchers. Quilt uses mc.jar. Other loaders use server.jar. Forge 1.17+ and NeoForge also use @user_jvm_args.txt before the profile heap options. Missing required files abort installation. Generated run.sh is not executed.
* Java selection probes /usr/lib/jvm/*/bin/java and reads Mojang version metadata. Offline defaults are Java 25 for 26.x, 21 from 1.20.5, 17 from 1.18, 16 for 1.17 and 8 for older releases. Overrides support 17, 21 and 25 at or above the requirement. Forge and NeoForge are pinned to the required major as a conservative compatibility check. Check individual mod requirements yourself. JAVA_HOME and PATH change only for child processes.

## Shared server properties

The tracked `shared.properties.txt` in the repository root sets `white-list=false` and `enforce-whitelist=false`. **These defaults disable the whitelist.** Review them before installing or updating a private server. Keep secrets out of this file.

Use one `key=value` per line. The first equals sign separates the key from the value. Blank lines and lines starting with `#` or `!` are ignored. Keys may contain letters, digits, dots, underscores and hyphens. Duplicate keys, malformed lines, continuations and overrides of `level-name` or `server-port` abort the operation.

With Minecraft stopped, run `mc apply-properties` for all installed profiles or `mc apply-properties vanilla` for just vanilla. Neither command starts the server. Each profile reports changed keys or prints `unchanged`. Changes are atomic per file, so an error on a later profile can leave earlier profiles updated. Rerunning skips unchanged files.

`mc install` and `mc update` apply these settings in staging alongside the profile port, after restoring protected files and before any restart. Matching values are replaced and missing keys are appended. Removing a shared key leaves its last installed value in place.

## Backup and recovery

Run `mc stop` then `mc backup`. Archives are UTC-stamped tar.gz files in backups/. Updates also retain the former directory as a timestamped .previous directory. Budget space for a full copy plus the archive. No automatic pruning occurs. Inspect .partial archives and hidden .stage-* directories after failures. A crash between the two directory renames can leave the installed path absent. Restore the corresponding .previous directory before restarting.

Update failures trigger shutdown even on pull or profile errors. A failure before backup completion leaves existing archives intact. After publication, validation or startup failure restores the previous directory once shutdown is confirmed. If shutdown times out or a rename fails, inspect Screen, the process lock, servers/ and backups/ before intervening. The Git checkout stays at the pulled revision. No forced termination is attempted.

To recover vanilla, stop all activity, verify Screen is empty and work as minecraft. Pick a trusted archive, inspect its contents and restore to a fresh directory. Keep the displaced installation until the restored world is verified.

```sh
set -eu
cd /opt/minecraft-manager
archive=backups/vanilla-REPLACE_WITH_TIMESTAMP.tar.gz
tar -tzf "$archive"
restore=$(mktemp -d servers/.restore-XXXXXX)
tar -xzf "$archive" -C "$restore"
test -f "$restore/vanilla/manager/profile.json"
if test -d servers/vanilla; then
    mv -T servers/vanilla "$restore/displaced"
fi
mv -T "$restore/vanilla" servers/vanilla
mc profile vanilla
mc status
mc start
```

Exit codes are 0 for success, 1 for operational errors, 2 for invalid CLI syntax and 3 for lock contention. Interactive viewers return their own exit codes.

## Local checks

Run `python3 -m unittest discover -s tests -v` from the repository root. Tests use temporary local Git repositories and a fresh Python worker. Screen, Java and mrpack-install are simulated. On a disposable Ubuntu host verify the EULA flow, console attachment, graceful shutdown, profile switching, modpack synchronization and a backup restore before considering migration.
