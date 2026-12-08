r"""Port Monitor - every program listening on a port on this PC: what it is, when it was last used, and a
Stop button for the ones you don't need.

A small local web app (http://127.0.0.1:7171, reachable from this PC only) that keeps watching in the
background, so "last used" means something: a port counts as used while another program - or another
device - is connected to it. Last-used times are kept in %LOCALAPPDATA%\PortMonitor\history.json.

    pythonw portmon.py                 start the monitor (or reuse the running one) and open its window
    pythonw portmon.py --background    watch without opening a window (what "Start with Windows" runs)
    python portmon.py --once           print what is listening right now and exit
    python portmon.py --shortcuts      (re)create the Start-menu and folder shortcuts
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import winapi

PORT = int(os.environ.get("PORTMON_PORT", "7171"))
HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
ICON = HERE / "portmon.ico"
DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PortMonitor"
HISTORY_FILE = DATA / "history.json"
SETTINGS_FILE = DATA / "settings.json"
PROGRAMS = Path(os.environ.get("APPDATA") or Path.home()) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
STARTUP_LINK = PROGRAMS / "Startup" / "Port Monitor.lnk"
POLL_SECONDS = 3.0
ME = os.getpid()
CPUS = os.cpu_count() or 1
WINDIR = (os.environ.get("SystemRoot") or "C:\\Windows").lower()
NO_WINDOW = 0x08000000
log = logging.getLogger("portmon")

# ------------------------------------------------------------------------------------------- what is what
WINDOWS_EXES = {"system", "svchost.exe", "lsass.exe", "wininit.exe", "services.exe", "spoolsv.exe", "csrss.exe",
                "smss.exe", "winlogon.exe", "dwm.exe", "searchindexer.exe", "fontdrvhost.exe", "registry",
                "memory compression", "secure system", "lsaiso.exe", "msmpeng.exe", "nissrv.exe"}
RUNTIMES = {"node.exe", "python.exe", "pythonw.exe", "py.exe", "pyw.exe", "deno.exe", "bun.exe", "workerd.exe",
            "ruby.exe", "php.exe", "php-cgi.exe", "java.exe", "javaw.exe", "dotnet.exe", "go.exe", "uvicorn.exe",
            "gunicorn.exe", "flask.exe", "streamlit.exe", "jupyter.exe", "jupyter-lab.exe", "jupyter-notebook.exe",
            "hugo.exe", "caddy.exe", "nginx.exe", "httpd.exe", "esbuild.exe", "air.exe", "ngrok.exe",
            "cloudflared.exe", "ollama.exe"}
DATABASES = {"postgres.exe": "PostgreSQL database", "mysqld.exe": "MySQL database", "mariadbd.exe": "MariaDB database",
             "mongod.exe": "MongoDB database", "redis-server.exe": "Redis", "memurai.exe": "Redis (Memurai)",
             "influxd.exe": "InfluxDB database", "clickhouse.exe": "ClickHouse database"}
SHELLS = {"cmd.exe", "bash.exe", "sh.exe", "powershell.exe", "pwsh.exe"}
WRAPPERS = RUNTIMES | SHELLS | set(DATABASES) | {"npm.exe", "npx.exe", "pnpm.exe", "yarn.exe", "uv.exe", "cargo.exe",
                                                 "nodemon.exe"}
NOT_WEB = {9229, 9222, 5432, 3306, 6379, 27017, 4317, 1433, 5672, 9092, 2181}

# exe name -> (name, what it's for)
APPS = {
    "steam.exe": ("Steam", "Steam: Remote Play, game downloads from other PCs on your network, and the client's own pages"),
    "steamwebhelper.exe": ("Steam", "Steam's built-in browser"),
    "spotify.exe": ("Spotify", "Spotify Connect: lets your phone and other devices find and control Spotify on this PC"),
    "spotifylauncher.exe": ("Spotify", "Spotify's launcher helper"),
    "discord.exe": ("Discord", "Lets games and websites show what you're doing in Discord (Rich Presence)"),
    "onedrive.exe": ("OneDrive", "OneDrive sync"),
    "onedrive.sync.service.exe": ("OneDrive", "OneDrive's sync engine, which the OneDrive app talks to"),
    "code.exe": ("Visual Studio Code", "VS Code's extensions: language servers, debugger, Python tools"),
    "cursor.exe": ("Cursor", "Cursor's extensions: language servers, debugger"),
    "dbeaver.exe": ("DBeaver", "DBeaver database app (an internal port while it's open)"),
    "msedge.exe": ("Microsoft Edge", "Web browser: casting, remote debugging or an installed web app"),
    "chrome.exe": ("Google Chrome", "Web browser: casting, remote debugging or an extension helper"),
    "firefox.exe": ("Firefox", "Web browser: remote debugging or a helper"),
    "brave.exe": ("Brave", "Web browser"),
    "claude.exe": ("Claude", "Claude app / Claude Code"),
    "ollama app.exe": ("Ollama", "Ollama's tray app"),
    "lm studio.exe": ("LM Studio", "Runs AI models on this PC (its API)"),
    "docker desktop.exe": ("Docker Desktop", "Docker"),
    "com.docker.backend.exe": ("Docker Desktop", "Docker's engine"),
    "tailscaled.exe": ("Tailscale", "Tailscale VPN: serves your private Tailscale network"),
    "tailscale-ipn.exe": ("Tailscale", "Tailscale's tray app"),
    "nordvpn-service.exe": ("NordVPN", "NordVPN's background service (the NordVPN app talks to it here)"),
    "nordvpn.exe": ("NordVPN", "NordVPN app"),
    "nvcontainer.exe": ("NVIDIA", "NVIDIA app / driver helper"),
    "nvidia web helper.exe": ("NVIDIA", "NVIDIA app helper"),
    "nvidia share.exe": ("NVIDIA", "NVIDIA overlay and sharing"),
    "ms-teams.exe": ("Microsoft Teams", "Teams"),
    "teams.exe": ("Microsoft Teams", "Teams"),
    "zoom.exe": ("Zoom", "Zoom"),
    "slack.exe": ("Slack", "Slack"),
    "whatsapp.exe": ("WhatsApp", "WhatsApp"),
    "telegram.exe": ("Telegram", "Telegram"),
    "obs64.exe": ("OBS Studio", "OBS remote control (websocket)"),
    "anydesk.exe": ("AnyDesk", "Remote desktop"),
    "teamviewer_service.exe": ("TeamViewer", "Remote desktop service"),
    "parsecd.exe": ("Parsec", "Remote desktop and game streaming"),
    "epicgameslauncher.exe": ("Epic Games", "Epic Games launcher"),
    "omencommandcenterbackground.exe": ("HP OMEN Gaming Hub", "OMEN Gaming Hub in the background"),
    "lightstudio-background.exe": ("OMEN Light Studio", "Keyboard and RGB lighting"),
}
SERVICE_WHAT = {
    "rpcss": "Windows core: lets programs find and call each other's services (RPC)",
    "rpceptmapper": "Windows core: lets programs find and call each other's services (RPC)",
    "cdpsvc": "Connected Devices Platform: Phone Link and nearby sharing",
    "dosvc": "Delivery Optimization: shares Windows Update downloads with other PCs",
    "schedule": "Task Scheduler", "eventlog": "Windows Event Log", "spooler": "Print Spooler (printing)",
    "samss": "Windows sign-in and security", "keyiso": "Windows sign-in and security",
    "vaultsvc": "Windows Credential Manager", "iphlpsvc": "IP Helper: IPv6 tunnels and port forwarding",
    "ssdpsrv": "SSDP Discovery: finds devices on your network (UPnP)",
    "fdrespub": "Network discovery: makes this PC visible on the network",
    "lanmanserver": "File and printer sharing (SMB)", "winrm": "Windows Remote Management",
    "termservice": "Remote Desktop", "sharedaccess": "Mobile hotspot / Internet Connection Sharing",
    "dnscache": "DNS Client", "mpssvc": "Windows Firewall", "wpnservice": "Windows notifications",
    "hns": "Host Networking Service (WSL, Hyper-V, containers)", "wslservice": "Windows Subsystem for Linux",
    "appinfo": "Runs programs as administrator (UAC)", "ikeext": "VPN key exchange (IKE)",
}
WINDOWS_EXES_NAMED = {  # exe -> (name, what it's for)
    "lsass.exe": ("Windows security (LSA)", "Windows sign-in and security: passwords, keys and saved credentials"),
    "wininit.exe": ("Windows startup", "Starts Windows' core services when the PC boots"),
    "services.exe": ("Windows service manager", "Starts and stops Windows services"),
    "spoolsv.exe": ("Print Spooler", "Printing"),
}
SYSTEM_PORTS = {139: "NetBIOS (older Windows file sharing)", 445: "File and printer sharing (SMB)",
                5357: "Network discovery (Web Services for Devices)", 5358: "Network discovery (secure)",
                2869: "UPnP and media sharing", 80: "Windows web service (HTTP.sys)", 443: "Windows web service (HTTPS)",
                5985: "Windows Remote Management", 47001: "Windows Remote Management"}
PORT_HINTS = {
    80: "web", 443: "web (HTTPS)", 135: "RPC endpoint mapper", 139: "NetBIOS", 445: "SMB file sharing",
    1433: "SQL Server", 3000: "dev web server", 3001: "dev web server", 3306: "MySQL", 4200: "Angular dev server",
    4317: "OpenTelemetry (gRPC)", 4318: "OpenTelemetry (HTTP)", 5000: "web app", 5040: "Connected Devices",
    5173: "Vite dev server", 5357: "network discovery", 5432: "PostgreSQL", 5500: "Live Server",
    6006: "TensorBoard", 6379: "Redis", 6463: "Discord RPC", 7680: "Delivery Optimization", 7860: "Gradio",
    8000: "web server", 8080: "web server", 8501: "Streamlit", 8787: "wrangler dev", 8788: "wrangler pages dev",
    8888: "Jupyter", 9222: "browser remote debugging", 9229: "Node.js debugger", 11434: "Ollama API",
    27017: "MongoDB", 27036: "Steam Remote Play / LAN transfers", 57621: "Spotify Connect",
}
TOOLS = [  # first match over all of a group's command lines decides what it is
    (r"wrangler\S*\s+pages\s+dev|wrangler[\\/].*\bpages\s+dev", "Cloudflare Pages dev server (wrangler pages dev)"),
    (r"wrangler", "Cloudflare Workers dev server (wrangler dev)"),
    (r"workerd", "Cloudflare Workers runtime (workerd)"),
    (r"[\\/]vite[\\/]|\bvite(\.js)?\b", "Vite dev server"),
    (r"[\\/]next[\\/]dist|next-server|\bnext\s+(dev|start)\b", "Next.js dev server"),
    (r"\bnuxi?\b", "Nuxt dev server"),
    (r"[\\/]astro[\\/]|\bastro\s+dev\b", "Astro dev server"),
    (r"svelte-kit|sveltekit", "SvelteKit dev server"),
    (r"react-scripts", "Create React App dev server"),
    (r"webpack-dev-server|webpack.*\bserve\b", "webpack dev server"),
    (r"@angular|\bng(\.js)?\s+serve\b", "Angular dev server"),
    (r"[\\/]@remix-run[\\/]|\bremix\s+dev\b", "Remix dev server"),
    (r"[\\/]gatsby[\\/]", "Gatsby dev server"),
    (r"[\\/]parcel[\\/]", "Parcel dev server"),
    (r"[\\/]expo[\\/]|\bexpo\s+start\b", "Expo (React Native) dev server"),
    (r"storybook", "Storybook"),
    (r"docusaurus", "Docusaurus docs preview"),
    (r"json-server", "Fake REST API (json-server)"),
    (r"live-server|http-server|[\\/]serve[\\/]", "Static file server"),
    (r"nodemon", "Node.js server (restarts on file changes)"),
    (r"uvicorn", "Python web API (uvicorn)"),
    (r"gunicorn|waitress", "Python web server"),
    (r"manage\.py\s+runserver", "Django dev server"),
    (r"\bflask\b", "Flask app"),
    (r"streamlit", "Streamlit app"),
    (r"gradio", "Gradio app"),
    (r"jupyter|ipykernel", "Jupyter notebooks"),
    (r"mkdocs", "MkDocs docs preview"),
    (r"http\.server", "Python static file server"),
    (r"ngrok", "ngrok tunnel"),
    (r"cloudflared", "Cloudflare tunnel"),
    (r"ollama", "Ollama (runs AI models on this PC)"),
]
ACTIVE_STATES = {"ESTABLISHED", "SYN_RCVD", "CLOSE_WAIT", "FIN_WAIT1", "FIN_WAIT2", "LAST_ACK", "CLOSING"}
SCRIPT_RX = re.compile(r"\.(m?js|cjs|ts|py|pyw|rb|php)$", re.I)


def _args(cmd: str | None) -> list[str]:
    return [a[1:-1] if len(a) > 1 and a[0] == a[-1] == '"' else a for a in re.findall(r'"[^"]*"|\S+', cmd or "")]


def _norm_cmd(cmd: str) -> str:
    return " ".join(_args(cmd)).lower()


def _paths(cmd: str | None) -> list[str]:
    return [a.replace("/", "\\") for a in _args(cmd) if re.match(r"^[A-Za-z]:[\\/]", a)]


def _pretty_cmd(cmd: str | None) -> str | None:
    """A command as you'd type it - `npx wrangler pages dev`, `python -m http.server` - not full exe paths."""
    a = _args(cmd)
    if not a:
        return cmd
    exe, rest = Path(a[0].replace("/", "\\")).stem, a[1:]
    for i, arg in enumerate(rest[:2]):  # node <...>/npx-cli.js wrangler ...  ->  npx wrangler ...
        low = arg.replace("\\", "/").lower()
        tool = next((t for t in ("npx", "npm", "pnpm", "yarn")
                     if low.endswith((f"/{t}-cli.js", f"/{t}", f"/{t}.js", f"/{t}.cjs"))), None)
        if tool:
            exe, rest = tool, rest[i + 1:]
            break
    return " ".join([exe] + [f'"{x}"' if not x or " " in x else x for x in rest])


def _is_claude(info: dict) -> bool:
    c = (info.get("cmd") or "").lower()
    return "claude-code" in c or "@anthropic-ai" in c or (info.get("path") or "").lower().endswith("\\claude.exe")


def _runs_one_command(name: str, cmd: str | None) -> bool:
    """A shell started just to run one command (cmd /c ..., bash <script>, powershell -Command ...) is part of
    the job it runs. A plain interactive shell - a terminal window - is not."""
    args = [a.lower() for a in _args(cmd)[1:]]
    if name == "cmd.exe":
        return any(a.startswith("/c") for a in args) and not any(a.startswith("/k") for a in args)
    if name in ("bash.exe", "sh.exe"):
        rest = [a for a in args if a not in ("--login", "-l", "--norc", "--noprofile")]
        return bool(rest) and "-i" not in rest
    if name in ("powershell.exe", "pwsh.exe"):
        return "-noexit" not in args and any(a in ("-command", "-c", "-file", "-f", "-encodedcommand", "-e", "-ec")
                                             for a in args)
    return True


def _exposure(addr: str) -> str:
    a = addr.lower()
    if a.startswith("127.") or a == "::1":
        return "local"
    if a in ("0.0.0.0", "::"):
        return "network"
    parts = a.split(".")
    if len(parts) == 4 and parts[0] == "100" and parts[1].isdigit() and 64 <= int(parts[1]) <= 127:
        return "tailnet"
    return "network"


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def settings() -> dict:
    return {"background": True} | _load_json(SETTINGS_FILE, {})


# ------------------------------------------------------------------------------------------- the watcher
class Collector:
    """Polls the TCP table every few seconds, groups listening sockets by the program (or dev-server process
    tree) behind them, and remembers when each one last had someone connected."""

    def __init__(self):
        self.lock = threading.RLock()
        self.my_sid = winapi.my_sid()
        self.infos: dict[int, dict] = {}
        self.cpu_last: dict[int, tuple[float, float, float]] = {}
        self.cpu_ema: dict[int, float] = {}
        self.services: dict[int, list] = {}
        self.services_at = 0.0
        self.windowed: set[int] = set()
        self.windowed_at = 0.0
        self.file_infos: dict[str, dict] = {}
        self.history: dict[str, dict] = _load_json(HISTORY_FILE, {})
        self.history_saved = time.time()
        self.history_dirty = False
        self.activity: dict[str, dict[int, int]] = defaultdict(dict)
        self.started = time.time()
        self.state: dict = {"groups": [], "generated": 0}
        self.last_ui = 0.0

    # --- per-process facts (cached; refreshed when Windows hands the pid to a new process)
    def info(self, pid: int, procs: dict) -> dict:
        u = winapi.usage(pid)
        started = u[0] if u else None
        inf = self.infos.get(pid)
        if inf is None or (started is not None and abs((inf.get("started") or 0) - started) > 1):
            inf = winapi.details(pid)
            inf.update(pid=pid, name=procs.get(pid, (0, ""))[1] or "", started=started)
            self.infos[pid] = inf
        inf["usage"] = u
        return inf

    def cores(self, pid: int, now: float) -> float:
        """CPU use of one process in cores (1.0 = one full core), smoothed over the last few polls."""
        u = (self.infos.get(pid) or {}).get("usage")
        if not u:
            return 0.0
        started, cpu, _mem = u
        last = self.cpu_last.get(pid)
        if last and abs(last[0] - started) < 1 and now - last[2] < 0.5:
            return self.cpu_ema.get(pid, 0.0)  # already measured this round (process shared by two groups)
        self.cpu_last[pid] = (started, cpu, now)
        if not last or abs(last[0] - started) > 1:
            return 0.0
        inst = max(0.0, (cpu - last[1]) / max(0.5, now - last[2]))
        ema = self.cpu_ema.get(pid)
        ema = inst if ema is None else 0.5 * ema + 0.5 * inst
        self.cpu_ema[pid] = ema
        return ema

    def file_info(self, path: str | None) -> dict:
        if not path:
            return {}
        if path not in self.file_infos:
            self.file_infos[path] = winapi.file_info(path)
        return self.file_infos[path]

    # --- which program a listening socket belongs to
    def dev_root(self, pid: int, procs: dict) -> int:
        """Climb from the listening process through the launchers that exist only to run it (npx, cmd /c,
        node wrappers...) so Stop ends the whole dev server, never the terminal or editor it was started from."""
        cur, cur_inf = pid, self.info(pid, procs)
        for _ in range(12):
            ppid = procs.get(cur, (0, ""))[0]
            if not ppid or ppid not in procs or ppid in (ME, 4):
                break
            pname = procs[ppid][1].lower()
            if pname not in WRAPPERS:
                break
            pinf = self.info(ppid, procs)
            if _is_claude(pinf) or pinf.get("sid") != cur_inf.get("sid"):
                break
            if pinf.get("started") and cur_inf.get("started") and pinf["started"] > cur_inf["started"] + 1:
                break  # that pid number now belongs to a newer, unrelated process
            if pname in SHELLS and not _runs_one_command(pname, pinf.get("cmd")):
                break
            cur, cur_inf = ppid, pinf
        return cur

    def app_root(self, pid: int, procs: dict) -> int:
        """The app's main process (e.g. Discord.exe above its renderer), so Quit closes the whole app."""
        cur, cur_inf = pid, self.info(pid, procs)
        name = cur_inf["name"].lower()
        for _ in range(8):
            ppid = procs.get(cur, (0, ""))[0]
            if not ppid or ppid not in procs or procs[ppid][1].lower() != name:
                break
            pinf = self.info(ppid, procs)
            if pinf.get("started") and cur_inf.get("started") and pinf["started"] > cur_inf["started"] + 1:
                break
            cur, cur_inf = ppid, pinf
        return cur

    def app_title(self, inf: dict) -> tuple[str, str]:
        name = inf["name"].lower()
        if name in APPS:
            return APPS[name]
        fi = self.file_info(inf.get("path"))
        title = fi.get("product") or fi.get("description") or Path(inf["name"]).stem
        what = fi.get("description") or title
        if fi.get("company") and fi["company"] not in what:
            what += " · " + fi["company"]
        return title, what

    def classify(self, pid: int, inf: dict, procs: dict) -> tuple[str, str, int]:
        """-> (group key, category, root pid). Categories: dev, app, service, windows, self."""
        name = inf["name"].lower()
        path = (inf.get("path") or "").lower()
        if pid == ME:
            return "self", "self", pid
        if pid == 4 or name == "system":
            return "win|system", "windows", pid
        mine = bool(inf.get("sid")) and inf["sid"] == self.my_sid
        svcs = self.services.get(pid)
        windows_exe = name in WINDOWS_EXES or (path.startswith(WINDIR) and name not in RUNTIMES)
        if svcs and (not mine or windows_exe):
            cat = "windows" if windows_exe else "service"
            return "svc|" + ",".join(sorted(s[0].lower() for s in svcs)), cat, pid
        if windows_exe:
            return "win|" + name, "windows", pid
        if not mine:
            return "other|" + (APPS.get(name, (name,))[0]).lower(), "service", pid
        if name in RUNTIMES or name in DATABASES or "\\node_modules\\" in path:
            if not _is_claude(inf):
                root = self.dev_root(pid, procs)
                rinf = self.infos[root]
                return "dev|" + _norm_cmd(rinf.get("cmd") or rinf["name"]) + "|" + (rinf.get("cwd") or "").lower(), \
                    "dev", root
        root = self.app_root(pid, procs)
        title = "Claude Code" if _is_claude(inf) else self.app_title(self.infos[root])[0]
        return "app|" + title.lower(), "app", root

    def subtree(self, root: int, procs: dict, children: dict) -> list[int]:
        out, stack, seen = [], [root], set()
        while stack and len(out) < 300:
            p = stack.pop()
            if p in seen:
                continue
            seen.add(p)
            out.append(p)
            pst = self.info(p, procs).get("started")
            for ch in children.get(p, ()):
                cst = self.info(ch, procs).get("started")
                if pst and cst and cst + 1 < pst:
                    continue  # started before its "parent": the parent pid was reused
                stack.append(ch)
        return out

    def client_name(self, peer: int | None, raddr: str, procs: dict) -> str:
        if peer and peer in procs:
            exe = procs[peer][1]
            return APPS.get(exe.lower(), (Path(exe).stem,))[0]
        if raddr.startswith("127.") or raddr == "::1":
            return "a program on this PC"
        return "device " + raddr + (" (Tailscale)" if _exposure(raddr) == "tailnet" else "")

    # --- one round
    def poll(self) -> dict:
        with self.lock:
            return self._poll()

    def _poll(self) -> dict:
        now = time.time()
        conns = winapi.tcp_table()
        procs = winapi.process_table()
        if now - self.services_at > 60:
            self.services, self.services_at = winapi.services(), now
        if now - self.windowed_at > 10:
            self.windowed, self.windowed_at = winapi.visible_window_pids(), now
        children: dict[int, list[int]] = defaultdict(list)
        for pid, (ppid, _n) in procs.items():
            if pid != ppid:
                children[ppid].append(pid)

        groups: dict[str, dict] = {}
        for c in conns:
            if c["state"] != "LISTEN" or c["pid"] not in procs:
                continue
            inf = self.info(c["pid"], procs)
            key, cat, root = self.classify(c["pid"], inf, procs)
            g = groups.setdefault(key, {"key": key, "category": cat, "roots": set(), "listeners": set(),
                                        "sockets": [], "root_sockets": defaultdict(int)})
            g["roots"].add(root)
            g["root_sockets"][root] += 1
            g["listeners"].add(c["pid"])
            g["sockets"].append(c)

        peer_of = {(c["laddr"], c["lport"], c["raddr"], c["rport"]): c["pid"] for c in conns if c["state"] != "LISTEN"}
        out = []
        for g in groups.values():
            try:
                out.append(self.describe(g, conns, peer_of, procs, children, now))
            except Exception:  # one odd process must not blank the whole list
                log.exception("could not describe %s", g["key"])
        self.prune(procs)
        order = {"dev": 0, "app": 1, "service": 2, "self": 3, "windows": 4}
        out.sort(key=lambda x: (order.get(x["category"], 9), not x["idle_cpu_warning"], x["active"],
                                x["name"].lower()))
        if self.history_dirty and now - self.history_saved > 30:
            self.save_history()
        self.state = {"groups": out, "generated": now, "watching_since": self.started, "cpus": CPUS, "me": ME,
                      "history_since": min((h.get("first_seen", now) for h in self.history.values()), default=now),
                      "settings": settings(), "autostart": STARTUP_LINK.exists(), "port": PORT}
        return self.state

    def describe(self, g: dict, conns: list, peer_of: dict, procs: dict, children: dict, now: float) -> dict:
        cat, key = g["category"], g["key"]
        roots = sorted(g["roots"])
        members: list[int] = []
        if cat in ("dev", "app"):
            for r in roots:
                members += [p for p in self.subtree(r, procs, children) if p not in members]
        else:
            members = sorted(g["listeners"])
        member_set = set(members)
        infos = [self.info(p, procs) for p in members]
        listener_infos = [self.infos[p] for p in sorted(g["listeners"])]
        root_inf = self.infos[max(roots, key=lambda r: g["root_sockets"][r])]  # the main one names the group

        # ports, merged across addresses (0.0.0.0 and :: are the same port to you)
        ports: dict[int, dict] = {}
        rank = {"local": 0, "tailnet": 1, "network": 2}
        for s in g["sockets"]:
            p = ports.setdefault(s["lport"], {"port": s["lport"], "addrs": [], "exposure": "local",
                                             "hint": PORT_HINTS.get(s["lport"], "")})
            if s["laddr"] not in p["addrs"]:
                p["addrs"].append(s["laddr"])
            if rank[_exposure(s["laddr"])] > rank[p["exposure"]]:
                p["exposure"] = _exposure(s["laddr"])
        port_list = sorted(ports.values(), key=lambda p: (p["port"] >= 49152, p["port"]))
        nums = set(ports)

        # who is connected: anything outside this program talking to one of its listening ports
        clients, active, recent = set(), False, False
        for c in conns:
            st = c["state"]
            if st == "LISTEN":
                continue
            if st == "TIME_WAIT":  # closed in the last few minutes (Windows no longer says by whom)
                port = c["lport"] if c["lport"] in nums else c["rport"] if c["rport"] in nums and (
                    c["raddr"].startswith("127.") or c["raddr"] == "::1") else None
                if port and port < 49152:  # high "dynamic" ports are a program's own plumbing, not visitors
                    recent = True
                continue
            if c["lport"] not in nums or c["pid"] not in member_set or st not in ACTIVE_STATES:
                continue
            peer = peer_of.get((c["raddr"], c["rport"], c["laddr"], c["lport"]))
            if peer in member_set:
                continue  # the program talking to itself (e.g. wrangler <-> workerd)
            active = True
            clients.add(self.client_name(peer, c["raddr"], procs))

        cores = sum(self.cores(p, now) for p in members)
        mem = sum(((self.infos.get(p) or {}).get("usage") or (0, 0, 0))[2] for p in members)
        started = min((i["started"] for i in (self.infos[r] for r in roots) if i.get("started")), default=None)
        labels = self.labels(g, cat, root_inf, infos, listener_infos)

        h = self.history.setdefault(key, {"first_seen": now})
        h["name"] = labels["name"]
        h["last_running"] = now
        if active:
            h["last_used"] = now
            if clients:
                h["last_clients"] = sorted(clients)[:5]
            self.history_dirty = True
        elif recent and (h.get("last_used") or 0) < now - 60:
            h["last_used"] = now - 60
            self.history_dirty = True
        minute = int(now // 60)
        act = self.activity[key]
        if active or recent:
            act[minute] = max(act.get(minute, 0), len(clients) or 1)
        for m in [m for m in act if m < minute - 59]:
            del act[m]

        # can it be stopped from here?
        stoppable, locked = False, None
        if cat == "self":
            locked = "This is Port Monitor itself. Use Quit at the top to stop it."
        elif cat == "windows":
            locked = "Part of Windows."
        elif cat == "service":
            locked = "Runs as a Windows service. Turn it off in its own app's settings."
        elif not all(self.infos[r].get("can_stop") for r in roots):
            locked = "Runs as administrator, so Port Monitor can't stop it."
        else:
            stoppable = True
        has_window = bool(member_set & self.windowed)
        last_used = h.get("last_used")
        idle = not active and not recent
        long_idle = idle and ((last_used and now - last_used > 1800) or
                              (not last_used and started and now - started > 3600))
        is_db = labels["kind"] == "database"
        web_port = next((p["port"] for p in port_list if p["port"] < 49152 and p["port"] not in NOT_WEB), None)
        return {
            "key": key, "category": cat, **labels,
            "ports": port_list,
            "web_port": web_port if cat == "dev" and not is_db else None,
            "roots": [{"pid": r, "started": self.infos[r].get("started")} for r in roots],
            "started": started,
            "processes": [{"pid": i["pid"], "name": i["name"], "cmd": i.get("cmd"), "started": i.get("started")}
                          for i in infos[:40]],
            "process_count": len(members),
            "restart": self.restart_hint(g, procs) if cat == "dev" else None,
            "cpu_cores": round(cores, 2), "cpu_pct": round(100 * cores / CPUS, 1), "mem_mb": round(mem / 2 ** 20),
            "clients": sorted(clients), "active": active, "recent": recent,
            "last_used": last_used, "last_clients": h.get("last_clients", []), "first_seen": h["first_seen"],
            "activity": [act.get(m, 0) for m in range(minute - 59, minute + 1)],
            "has_window": has_window,
            "stoppable": stoppable, "locked": locked,
            "stop_label": "Quit app" if cat == "app" else "Stop",
            "idle_cpu_warning": idle and cores >= 0.3,
            "bulk": bool(stoppable and cat == "dev" and long_idle),
            "bulk_default": bool(stoppable and cat == "dev" and long_idle and not has_window and not is_db),
        }

    def labels(self, g: dict, cat: str, root_inf: dict, infos: list, listener_infos: list) -> dict:
        """name / what it's for / folder for a group."""
        if cat == "self":
            return {"name": "Port Monitor", "what": "This app: watches the ports on this PC", "kind": "app",
                    "folder": str(HERE), "context": None, "warn": None}
        if cat in ("windows", "service"):
            pid = sorted(g["listeners"])[0]
            inf = self.infos[pid]
            name = inf["name"].lower()
            svcs = self.services.get(pid) or []
            if pid == 4 or name == "system":
                parts = [SYSTEM_PORTS.get(s["lport"]) for s in g["sockets"]]
                what = "; ".join(dict.fromkeys(p for p in parts if p)) or "Windows networking"
                return {"name": "Windows networking", "what": what, "kind": "windows", "folder": None,
                        "context": None, "warn": None}
            if name in APPS:
                title, what = APPS[name]
            elif name in WINDOWS_EXES_NAMED:
                title, what = WINDOWS_EXES_NAMED[name]
            elif svcs:
                title = svcs[0][1] or svcs[0][0]
                what = "; ".join(dict.fromkeys(SERVICE_WHAT.get(s[0].lower(), s[1]) for s in svcs))
            else:
                title, what = Path(inf["name"]).stem, "Windows component"
            return {"name": title, "what": what, "kind": cat, "folder": None, "context": None, "warn": None}
        if cat == "app":
            inf = listener_infos[0]
            if _is_claude(inf):
                return {"name": "Claude Code", "what": "Claude Code (an editor link or tool server)", "kind": "app",
                        "folder": None, "context": None,
                        "warn": "This is part of Claude Code - quitting it can end a Claude session."}
            title, what = self.app_title(root_inf)
            folder = str(Path(root_inf["path"]).parent) if root_inf.get("path") else None
            return {"name": title, "what": what, "kind": "app", "folder": folder, "context": None,
                    "warn": f"This quits {title} completely."}

        # dev servers and databases: what tool, which project
        cmds = " ".join(i.get("cmd") or "" for i in infos)
        db = next((DATABASES[i["name"].lower()] for i in listener_infos if i["name"].lower() in DATABASES), None)
        what = db or next((label for rx, label in TOOLS if re.search(rx, cmds, re.I)), None)
        script = None
        for inf in listener_infos + [root_inf]:
            script = next((a for a in _args(inf.get("cmd"))[1:] if SCRIPT_RX.search(a)), None)
            if script:
                break
        if not what:
            runtime = listener_infos[0]["name"].lower()
            kind = {"node.exe": "Node.js", "python.exe": "Python", "pythonw.exe": "Python", "deno.exe": "Deno",
                    "bun.exe": "Bun", "java.exe": "Java", "javaw.exe": "Java", "php.exe": "PHP",
                    "ruby.exe": "Ruby", "dotnet.exe": ".NET"}.get(runtime, Path(runtime).stem)
            what = f"{kind} server ({Path(script).name})" if script else f"{kind} program"
        folder = self.project_dir(infos, root_inf, listener_infos, db is not None)
        name = Path(folder).name if folder else (Path(script).stem if script else Path(root_inf["name"]).stem)
        context = None
        if folder:
            parts = Path(folder).parts
            context = " › ".join(parts[-3:-1]) if len(parts) > 3 else None
        return {"name": name, "what": what, "kind": "database" if db else "server", "folder": folder,
                "context": context, "warn": None}

    def restart_hint(self, g: dict, procs: dict) -> dict:
        """The command that started it: the first process on the way down from the root to a listening process
        that isn't a shell wrapper (`bash -c ...`, `cmd /c ...`), so the hint reads like what you typed."""
        listener = min(g["listeners"])
        chain, cur = [listener], listener
        for _ in range(12):
            if cur in g["roots"]:
                break
            ppid = procs.get(cur, (0, ""))[0]
            if not ppid or ppid not in procs:
                break
            chain.append(ppid)
            cur = ppid
        for pid in reversed(chain):
            inf = self.infos.get(pid) or {}
            if inf.get("name", "").lower() not in SHELLS and inf.get("cmd"):
                return {"cmd": _pretty_cmd(inf["cmd"]), "cwd": inf.get("cwd")}
        inf = self.infos.get(listener) or {}
        return {"cmd": _pretty_cmd(inf.get("cmd")), "cwd": inf.get("cwd")}

    @staticmethod
    def project_dir(infos: list, root_inf: dict, listener_infos: list, is_db: bool) -> str | None:
        home = str(Path.home()).lower()

        def usable(d: str | None) -> bool:
            if not d:
                return False
            low = d.lower().rstrip("\\")
            return not (low.startswith(WINDIR) or low == home or len(low) <= 3 or "\\program files" in low)

        if is_db:
            for inf in listener_infos:
                a = _args(inf.get("cmd"))
                if "-D" in a and a.index("-D") + 1 < len(a):
                    d = Path(a[a.index("-D") + 1].replace("/", "\\"))
                    return str(d.parent if d.name.lower() in ("data", "pgdata", "db", "database") else d)
        for inf in infos:  # anything running out of a project's node_modules names that project
            for p in _paths(inf.get("cmd")) + [inf.get("path") or ""]:
                i = p.lower().find("\\node_modules\\")
                if i > 3 and usable(p[:i]) and "\\appdata\\roaming\\npm" not in p.lower():  # not global npm/npx
                    return p[:i]
        for inf in listener_infos + [root_inf]:  # where the server itself runs beats where its launcher started
            if usable(inf.get("cwd")):
                return inf["cwd"]
        for inf in listener_infos + [root_inf]:
            for p in _paths(inf.get("cmd"))[1:]:
                if SCRIPT_RX.search(p) and usable(str(Path(p).parent)):
                    return str(Path(p).parent)
        return None

    def prune(self, procs: dict) -> None:
        for d in (self.infos, self.cpu_last, self.cpu_ema):
            for pid in [p for p in d if p not in procs]:
                del d[pid]

    def save_history(self) -> None:
        cutoff = time.time() - 60 * 86400  # forget programs not seen for two months
        self.history = {k: v for k, v in self.history.items() if v.get("last_running", 0) > cutoff}
        try:
            _save_json(HISTORY_FILE, self.history)
            self.history_dirty = False
            self.history_saved = time.time()
        except OSError:
            log.exception("could not save history")

    def group(self, key: str) -> dict | None:
        return next((g for g in self.state.get("groups", []) if g["key"] == key), None)


collector: Collector | None = None


# ------------------------------------------------------------------------------------------- actions
def _run(cmd: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW, timeout=timeout)


def stop_group(key: str, roots_seen: list[dict]) -> dict:
    """Stop the program(s) behind a group: a database is asked to shut down cleanly first; everything else
    is ended with its whole process tree (taskkill /T /F). Refuses anything that changed since you looked."""
    with collector.lock:
        g = collector.group(key)
        if not g:
            return {"ok": False, "message": "It's no longer running."}
        if not g["stoppable"]:
            return {"ok": False, "message": g["locked"] or "This one can't be stopped here."}
        seen = {(r["pid"], round(r.get("started") or 0)) for r in roots_seen}
        now_roots = {(r["pid"], round(r.get("started") or 0)) for r in g["roots"]}
        if seen != now_roots:
            return {"ok": False, "message": "It restarted since you looked. Check it again and retry."}
        ports = [p["port"] for p in g["ports"]]
        name = g["name"]
        if g["kind"] == "database":
            for p in g["processes"]:
                if p["name"].lower() == "postgres.exe":
                    _stop_postgres(collector.infos.get(p["pid"]) or {})
                    break
        messages = []
        for r in g["roots"]:
            try:
                res = _run(["taskkill", "/PID", str(r["pid"]), "/T", "/F"])
                if res.returncode not in (0, 128):  # 128: it had already exited
                    messages.append((res.stdout + res.stderr).strip())
            except (OSError, subprocess.SubprocessError) as e:
                messages.append(str(e))
    still: list[int] = []
    for _ in range(12):  # give it a few seconds to let go of its ports
        time.sleep(0.5)
        listening = {c["lport"] for c in winapi.tcp_table() if c["state"] == "LISTEN"}
        still = [p for p in ports if p in listening]
        if not still:
            break
    collector.poll()
    if still:
        return {"ok": False, "message": f"{name} was asked to stop but ports {', '.join(map(str, still))} are "
                                        f"still open." + (" " + messages[0] if messages else "")}
    log.info("stopped %s (ports %s)", key, ports)
    many = len(ports) > 1
    return {"ok": True, "message": f"Stopped {name}. Port{'s' if many else ''} {', '.join(map(str, ports))} "
                                   f"{'are' if many else 'is'} free."}


def _stop_postgres(inf: dict) -> None:
    """Ask PostgreSQL to shut down cleanly (pg_ctl stop -m fast) before anything is force-closed."""
    a = _args(inf.get("cmd"))
    if not inf.get("path") or "-D" not in a or a.index("-D") + 1 >= len(a):
        return
    pg_ctl = Path(inf["path"]).with_name("pg_ctl.exe")
    if pg_ctl.exists():
        try:
            _run([str(pg_ctl), "stop", "-D", a[a.index("-D") + 1], "-m", "fast", "-w", "-t", "20"], timeout=30)
        except (OSError, subprocess.SubprocessError):
            log.exception("pg_ctl stop failed")


def open_folder(key: str) -> dict:
    g = collector.group(key)
    folder = g and g.get("folder")
    if not folder or not Path(folder).is_dir():
        return {"ok": False, "message": "Folder not found."}
    os.startfile(folder)  # only ever a folder Port Monitor itself worked out for a running program
    return {"ok": True}


def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def make_shortcut(link: Path, args: str, description: str) -> None:
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:PM_LINK); $s.TargetPath = $env:PM_TARGET; "
              "$s.Arguments = $env:PM_ARGS; $s.WorkingDirectory = $env:PM_DIR; $s.IconLocation = $env:PM_ICON; "
              "$s.Description = $env:PM_DESC; $s.Save()")
    env = dict(os.environ, PM_LINK=str(link), PM_TARGET=_pythonw(), PM_ARGS=args, PM_DIR=str(HERE),
               PM_ICON=str(ICON), PM_DESC=description)
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                   creationflags=NO_WINDOW, timeout=30, check=True, capture_output=True)


def set_autostart(on: bool) -> dict:
    if on:
        make_shortcut(STARTUP_LINK, f'"{HERE / "portmon.py"}" --background',
                      "Port Monitor - watches your ports in the background")
    else:
        STARTUP_LINK.unlink(missing_ok=True)
    return {"ok": True, "autostart": STARTUP_LINK.exists()}


def open_window() -> None:
    """Show the monitor in its own app window (Edge app mode, no tabs or address bar), else the browser."""
    url = f"http://127.0.0.1:{PORT}/"
    for edge in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(edge):
            subprocess.Popen([edge, f"--app={url}", "--window-size=1280,900"])
            return
    os.startfile(url)


# ------------------------------------------------------------------------------------------- web server
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".ico": "image/x-icon", ".svg": "image/svg+xml", ".png": "image/png"}
server: ThreadingHTTPServer | None = None


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows reuse would let a second copy share the port
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    server_version = "PortMonitor"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data).encode(), "application/json")

    def _host_ok(self) -> bool:  # blocks DNS-rebinding tricks: only our own address may be used
        return self.headers.get("Host", "") in ALLOWED_HOSTS

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        path = urlsplit(self.path).path
        if path == "/api/state":
            collector.last_ui = time.time()
            return self._json(collector.state)
        if path == "/api/ping":
            return self._json({"app": "portmon", "pid": ME})
        name = "index.html" if path == "/" else path.lstrip("/")
        f = WEB / name
        if "/" in name or "\\" in name or not f.is_file() or f.suffix not in TYPES:
            return self._send(404, b"not found", "text/plain")
        csp = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self._send(200, f.read_bytes(), TYPES[f.suffix], {"Content-Security-Policy": csp})

    def do_POST(self):
        # Only this page may act: right host, same origin, and a custom header that other sites can't send
        # without a CORS preflight (which this server never grants).
        origin = self.headers.get("Origin")
        if not self._host_ok() or self.headers.get("X-Portmon") != "1" or (origin and origin not in ALLOWED_ORIGINS):
            return self._send(403, b"forbidden", "text/plain")
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 65536)
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, b"bad request", "text/plain")
        path = urlsplit(self.path).path
        try:
            if path == "/api/stop":
                return self._json(stop_group(str(body.get("key", "")), list(body.get("roots") or [])))
            if path == "/api/open-folder":
                return self._json(open_folder(str(body.get("key", ""))))
            if path == "/api/autostart":
                return self._json(set_autostart(bool(body.get("enabled"))))
            if path == "/api/settings":
                s = settings() | {"background": bool(body.get("background"))}
                _save_json(SETTINGS_FILE, s)
                return self._json({"ok": True, "settings": s})
            if path == "/api/quit":
                self._json({"ok": True})
                threading.Thread(target=shutdown, daemon=True).start()
                return None
        except Exception as e:  # report, don't crash the server
            log.exception("POST %s failed", path)
            return self._json({"ok": False, "message": str(e)}, 500)
        return self._send(404, b"not found", "text/plain")


def shutdown() -> None:
    time.sleep(0.3)
    if collector:
        collector.save_history()
    if server:
        server.shutdown()


def watch_loop(background_start: bool) -> None:
    while True:
        try:
            collector.poll()
        except Exception:
            log.exception("poll failed")
        # With "keep watching" off, close once the window has been gone for a while.
        if not background_start and not settings().get("background", True) and collector.last_ui \
                and time.time() - collector.last_ui > 25:
            shutdown()
            return
        time.sleep(POLL_SECONDS)


def _running_copy() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/ping", timeout=2) as r:
            return json.load(r).get("app") == "portmon"
    except (OSError, ValueError):
        return False


def print_once() -> None:
    c = Collector()
    c.poll()
    time.sleep(1.5)
    state = c.poll()
    for g in state["groups"]:
        ports = ",".join(str(p["port"]) for p in g["ports"])
        used = "IN USE (" + ", ".join(g["clients"]) + ")" if g["active"] else (
            "recent" if g["recent"] else "idle")
        print(f"{g['category']:8} {g['name'][:28]:28} {ports[:34]:34} {used[:36]:36} cpu {g['cpu_cores']:.2f}"
              f"  {'stop' if g['stoppable'] else 'locked'}  {g['what'][:60]}")


def main(argv=None) -> None:
    global collector, server
    ap = argparse.ArgumentParser(description="Port Monitor")
    ap.add_argument("--background", action="store_true", help="watch without opening a window")
    ap.add_argument("--once", action="store_true", help="print what is listening right now and exit")
    ap.add_argument("--shortcuts", action="store_true", help="create the Start-menu and folder shortcuts")
    args = ap.parse_args(argv)
    if args.once:
        return print_once()
    if args.shortcuts:
        for link in (PROGRAMS / "Port Monitor.lnk", Path.home() / "Desktop" / "Port Monitor.lnk", HERE / "Port Monitor.lnk"):
            make_shortcut(link, f'"{HERE / "portmon.py"}"', "Port Monitor - see and stop programs using ports")
            print("created", link)
        return None
    DATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=str(DATA / "portmon.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        if _running_copy():
            if not args.background:
                open_window()
            return None
        winapi.message_box(f"Port {PORT} is already used by another program, so Port Monitor can't start.")
        return None
    collector = Collector()
    collector.poll()
    threading.Thread(target=watch_loop, args=(args.background,), daemon=True, name="watch").start()
    if not args.background:
        open_window()
    log.info("watching on http://127.0.0.1:%s (pid %s)", PORT, ME)
    server.serve_forever()
    collector.save_history()
    return None


if __name__ == "__main__":
    main()
