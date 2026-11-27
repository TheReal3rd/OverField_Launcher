# Client connect packet log

The `redir_connect` hook (Linux `LD_PRELOAD` / Windows DLL) logs every TCP
`connect` the game makes, plus DNS rewrites for official hosts.

## Enable

On by default when launching via `launcher_gui` / `launch.sh`.

| Env | Meaning |
|-----|---------|
| `OF_REDIR_LOG=1` | Enable (default) |
| `OF_REDIR_LOG=0` | Disable |
| `OF_REDIR_LOG_PATH` | Log file path |

Typical path: `.of-launch-logs/of-redir-connect.log` or
`$XDG_RUNTIME_DIR/of-launch-$USER/of-redir-connect.log`.

## Line format

```
HH:MM:SS.mmm CONNECT 43.167.182.21:443 (tls-http) -> 127.0.0.1:21000 (tls-http) rc=0 [REDIR]
HH:MM:SS.mmm DNS getaddrinfo sdkapi-of-global.inutan.com:443 -> 127.0.0.1 (redir host)
```

- **tls-http** — client expects TLS (`login.key` on of-ps)
- **clear-http** — plain HTTP
- **game-tcp** — game gate (no TLS)
- **`[REDIR]`** — destination was rewritten toward of-ps

## Watch live

```bash
tail -f "${XDG_RUNTIME_DIR:-/tmp}/of-launch-$USER/of-redir-connect.log"
# or
tail -f .of-launch-logs/of-redir-connect.log
```

Look for any `CONNECT` to public IPs **without** `[REDIR]`, or `clear-http`
while `ssl=1` (scheme/key mismatch).
