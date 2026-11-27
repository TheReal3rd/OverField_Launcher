# Windows `redir_connect.dll`

Winsock `connect` / `WSAConnect` hook used by the native Windows launcher
(parity with Linux `redir_connect.c` + `LD_PRELOAD`).

## Build

```bat
tools\build_redir_win.bat
```

Requires **MinGW gcc** or **MSVC `cl`** on `PATH`. Optional env:

- `OF_HTTP_PORT` (default `21000`)
- `OF_GAME_PORT` (default `11033`)
- `OF_REDIR_HOST` (default `127.0.0.1`)

Output: `tools\redir_connect.dll`

The launcher rebuilds the DLL when host/ports change if `gcc` is available;
otherwise it reuses an existing DLL and logs a warning.

## Inject

`launcher_core.launch_game` on Windows creates `OverField\launcher.exe` suspended,
injects this DLL via `win_inject.py` (`LoadLibraryW`), then resumes the thread.
