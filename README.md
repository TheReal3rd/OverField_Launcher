# OverField launcher

Linux and Windows helper for this private OverField server. It hosts `of-ps-main` on this machine, or joins a server that is already running. The game client stays on `127.0.0.1`.

The server is a separate checkout of [of-ps](https://github.com/byzp/of-ps), placed in `of-ps-main`. It is not committed in this repository.

## Requirements

- Python 3.10 or newer, with Tk (`python3-tk` on Debian or Ubuntu).
- The OverField client at `OverField/launcher.exe`. The client is not included. This tree targets the global client **1.0.9** (build `ef00bcd296e82ea4ebeeced2acc8d6e0`, Unity **2021.3.45f2**). Resource package `2026-10-24-12-00-58_2026-11-23-15-53-19`.
- Linux: Wine and `gcc`. The connect redirect is compiled on launch.
- Windows: `tools/build_redir_win.bat` for the redirect DLL.
- Host mode: `of-ps-main` with its virtualenv (`requirements-server.txt`).
- Join mode: the dedicated server must accept TCP `21011`.

`./launch.sh` opens the window. `launcher.bat` does the same on Windows. `./launch.sh --clear-certs` deletes saved relay and login certificates. `./launch_mp.sh` is a local multiplayer test and needs the server checkout.

```bash
of-ps-main/venv/bin/python tests/run.py
```

That run checks launcher settings, HTTP dispatch, a new-account login, the main game systems, and the join landing. It does not start the game client.

## Differences from the original server

The original project is [byzp/of-ps](https://github.com/byzp/of-ps). It expects `python main.py` and mitmproxy (`Redirect.py`) in front of the client.

This setup replaces that proxy:

- The client talks only to `127.0.0.1`. HTTP is port `21000`. Game TCP is port `11033`.
- Join mode carries those two ports to the real server inside TLS on port `21011`. The open network does not see the game ports.
- Official domains (`inutan.com`, `volces.com`, `volcengineapi.com`) are rewritten to that landing. Numeric IP addresses are not rewritten. Game files are not switched to HTTPS.
- Host mode starts the server with the game tunnel off. Friends still join through port `21011`.
- Last launcher settings are stored in `~/.config/of-ps/launcher.json`.

Server behavior that is not in the original is described in `of-ps-main/README.md`.

## Layout

| Path | Role |
| --- | --- |
| `launch.sh`, `launcher.bat` | Start the window |
| `launcher_gui.py` | Host or join window |
| `launcher_core.py` | Patch the client, build the redirect, start the server or the landing |
| `launcher_mp_gui.py`, `launch_mp.sh` | Local multiplayer test |
| `patch_client.py` | Write the server address into the local client |
| `redir_connect.c` | Linux/Wine domain redirect |
| `redir_connect_win.c` | Windows domain redirect |
| `tools/game_relay_hop.py` | Local landing used in join mode |
| `tests/` | Server and launcher checks |
| `OverField/` | Installed client. Not in git |
| `of-ps-main/` | Private server checkout. Own git repo, not in this one |
