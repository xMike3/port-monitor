# Port Monitor

See every program on this PC that is listening on a port: what it is, whether anyone is using it, and
when it was last used. Stop the ones you don't need with one click.

Open it with the **Port Monitor** icon on your Desktop or from **Start menu → All apps → Port Monitor**. It opens in its own
window at http://127.0.0.1:7171, which only this PC can reach.

## Reading the cards

| Dot | Meaning |
|---|---|
| green | In use: another program or device is connected right now, or was in the last few minutes |
| amber | Idle dev server: nobody connected (maybe forgotten) |
| red | Idle **but busy**: nobody connected, yet it keeps the CPU working (probably stuck) |
| grey | An app, background service or Windows itself |

- **Port badges**: plain = this PC only; amber dot = other devices on your network can reach it;
  blue dot = reachable over your Tailscale network. Grey numbers are high "dynamic" ports a program uses
  internally.
- **Last used** counts only connections from *outside* the program (a dev server talking to its own
  helpers doesn't count). Port Monitor can only see this while it runs, so leave
  **Settings → Keep watching after I close this window** on (and optionally **Start with Windows**).
- **last hour** strip: one bar per minute; green bars are minutes when someone was connected.

## Stopping things

- **Stop** (projects and dev servers) ends the whole process tree behind the ports. That means the
  `npx`/`cmd /c` launchers too, but never the terminal or editor you started it from. The dialog shows the
  command to start it again.
- **Quit app** closes an installed app completely (Steam, Spotify…).
- Databases (PostgreSQL) are asked to shut down cleanly first.
- **Stop idle dev servers** stops the ones nobody has used for a while; you tick which.
- Windows components and installed services (VPNs etc.) can't be stopped here, on purpose.

## Files

- `portmon.py`: watcher + local web server (Python 3 standard library only, nothing to install)
- `winapi.py`: Windows calls (port table, processes, services) via `ctypes`
- `web/`: the page
- History and settings live in `%LOCALAPPDATA%\PortMonitor\` (`history.json`, `settings.json`,
  `portmon.log`).

Command line: `python portmon.py --once` prints what's listening; `--background` watches without opening
a window; `--shortcuts` recreates the shortcuts. Set `PORTMON_PORT` to use a port other than 7171.
