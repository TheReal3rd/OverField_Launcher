# OverField launcher

Linux and Windows helper that points the OverField client at a private server. It can start a local server when that server is installed beside this folder, or join a server that is already running somewhere else.

The private server itself is not part of this repository. Place a separate `of-ps-main` checkout next to these files when you want Host mode.

## What it does

- Opens a window where you choose **Host local private server** or **Join external server**.
- Remembers the last mode, address, and ports in `~/.config/of-ps/launcher.json`.
- Patches the local game client so official update and dispatch names land on the server you chose.
- On Linux, builds a small `redir_connect.so` and preloads it under Wine so those connections stay on your server.
- Join mode keeps the game on `127.0.0.1` and carries that traffic to the real server over the encrypted landing on port `21011`.
- Host mode starts `of-ps-main` on this machine when that folder is present.

`./launch.sh` opens the window. `./launch.sh --cli --help` lists the scripted options. `launcher.bat` starts the same window on Windows. `./launch_mp.sh` is a separate single-machine multiplayer test and needs the server checkout.

## Requirements

- Python 3.10 or newer, with Tk (`python3-tk` on Debian or Ubuntu).
- The OverField client installed at `OverField/launcher.exe` next to the launcher. The client is not included here.
- Linux play: Wine and `gcc` (the redirect library is compiled on launch).
- Windows play: the redirect DLL build in `tools/build_redir_win.bat`.
- Host mode: an `of-ps-main` checkout in this folder, with its own Python virtualenv. That project is not in this repo.
- Join mode: the dedicated server must be running and TCP `21011` must be open. The game still uses HTTP `21000` and game TCP `11033` on the machine you are sitting at.

## Layout

| File | Role |
| --- | --- |
| `launcher_gui.py` | Settings window |
| `launcher_core.py` | Patch, redirect, server start, and join landing |
| `patch_client.py` | Writes the server address into the local client |
| `redir_connect.c` | Linux/Wine connect redirect |
| `redir_connect_win.c` | Windows connect redirect |
| `tools/game_relay_hop.py` | Local landing used when joining a remote server |
| `launch.sh` | Linux entry point |
