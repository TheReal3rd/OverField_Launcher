#!/usr/bin/env python3
"""OverField launcher GUI — host a local of-ps or join an external server."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Optional

import launcher_core as core


class LauncherApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("OverField Launcher")
        # Leave room for the log pane; shorter defaults left it unreadable.
        self.minsize(640, 760)
        self.geometry("720x860")
        self.configure(bg="#1a1f24")
        # Never auto-start; wait for the Launch button.
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._server_proc: Optional[object] = None
        self._busy = False
        self._game_proc: Optional[object] = None

        lan = core.guess_lan_ip()
        saved = core.load_launcher_settings()
        saved_host = str(saved.get("host") or "").strip()
        self._join_host = saved_host if saved_host not in ("", "127.0.0.1", "localhost") else ""
        self.mode = tk.StringVar(value=str(saved.get("mode") or "local"))
        self.host_var = tk.StringVar(value=saved_host or "127.0.0.1")
        self.advertise_var = tk.StringVar(value=str(saved.get("advertise") or lan))
        self.http_port_var = tk.StringVar(value=str(saved.get("http_port") or "21000"))
        self.game_port_var = tk.StringVar(value=str(saved.get("game_port") or "11033"))
        if "tunnel" in saved:
            tunnel_on = bool(saved.get("tunnel"))
        else:
            tunnel_on = core.tunnel_saved_enabled()
        self.tunnel_var = tk.BooleanVar(value=tunnel_on)
        self.pack_name_var = tk.StringVar(value=str(saved.get("pack_name") or ""))
        self.pack_dir_var = tk.StringVar(value=str(saved.get("pack_dir") or ""))

        self._build()
        self._on_mode_change()
        self._on_tunnel_change()
        self.log(f"Detected LAN IP: {lan}")
        self.log("Configure settings below, then press Launch.")
        self.log("Host = start of-ps here. Join = connect to another IP.")
        self.after(50, self._focus_window)

    def _focus_window(self) -> None:
        try:
            self.lift()
            self.attributes("-topmost", True)
            self.after(200, lambda: self.attributes("-topmost", False))
            self.focus_force()
        except tk.TclError:
            pass

    def _settings(self) -> dict:
        if self.mode.get() == "join":
            host = self.host_var.get().strip()
        else:
            host = self._join_host or self.host_var.get().strip()
        return {
            "mode": self.mode.get(),
            "host": host,
            "advertise": self.advertise_var.get().strip(),
            "http_port": self.http_port_var.get().strip(),
            "game_port": self.game_port_var.get().strip(),
            "tunnel": bool(self.tunnel_var.get()),
            "pack_name": self.pack_name_var.get().strip(),
            "pack_dir": self.pack_dir_var.get().strip(),
        }

    def _persist(self) -> None:
        try:
            core.save_launcher_settings(self._settings())
        except OSError:
            pass

    def _on_close(self) -> None:
        if self._busy:
            if not messagebox.askyesno("Busy", "A launch is in progress. Quit anyway?"):
                return
        self._persist()
        self.destroy()

    def _build(self) -> None:
        pad = {"padx": 16, "pady": 6}
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background="#1a1f24")
        style.configure("TLabelframe", background="#1a1f24", foreground="#e8eef2")
        style.configure("TLabelframe.Label", background="#1a1f24", foreground="#e8eef2")
        style.configure("TLabel", background="#1a1f24", foreground="#e8eef2")
        style.configure("TRadiobutton", background="#1a1f24", foreground="#e8eef2")
        style.configure("TCheckbutton", background="#1a1f24", foreground="#e8eef2")
        style.configure("TButton", padding=8)

        head = ttk.Frame(self)
        head.pack(fill="x", **pad)
        title = tk.Label(
            head,
            text="OVERFIELD",
            font=("DejaVu Sans", 22, "bold"),
            fg="#7fd4c5",
            bg="#1a1f24",
        )
        title.pack(anchor="w")
        sub = tk.Label(
            head,
            text="Private server launcher",
            font=("DejaVu Sans", 10),
            fg="#8a9aa6",
            bg="#1a1f24",
        )
        sub.pack(anchor="w")

        modes = ttk.LabelFrame(self, text="Mode")
        modes.pack(fill="x", **pad)
        ttk.Radiobutton(
            modes,
            text="Host local private server",
            variable=self.mode,
            value="local",
            command=self._on_mode_change,
        ).pack(anchor="w", padx=10, pady=4)
        ttk.Radiobutton(
            modes,
            text="Join external server",
            variable=self.mode,
            value="join",
            command=self._on_mode_change,
        ).pack(anchor="w", padx=10, pady=4)

        form = ttk.LabelFrame(self, text="Connection")
        form.pack(fill="x", **pad)

        self.host_label = ttk.Label(form, text="Server IP")
        self.host_label.grid(row=0, column=0, sticky="w", padx=10, pady=6)
        self.host_entry = ttk.Entry(form, textvariable=self.host_var, width=28)
        self.host_entry.grid(row=0, column=1, sticky="ew", padx=10, pady=6)

        self.adv_label = ttk.Label(form, text="Advertise IP (for others)")
        self.adv_label.grid(row=1, column=0, sticky="w", padx=10, pady=6)
        self.adv_entry = ttk.Entry(form, textvariable=self.advertise_var, width=28)
        self.adv_entry.grid(row=1, column=1, sticky="ew", padx=10, pady=6)

        ttk.Label(form, text="HTTP port").grid(row=2, column=0, sticky="w", padx=10, pady=6)
        ttk.Entry(form, textvariable=self.http_port_var, width=10).grid(
            row=2, column=1, sticky="w", padx=10, pady=6
        )
        ttk.Label(form, text="Game port").grid(row=3, column=0, sticky="w", padx=10, pady=6)
        ttk.Entry(form, textvariable=self.game_port_var, width=10).grid(
            row=3, column=1, sticky="w", padx=10, pady=6
        )
        form.columnconfigure(1, weight=1)

        tunnel = ttk.LabelFrame(self, text="Game tunnel")
        self.tunnel_frame = tunnel
        tunnel.pack(fill="x", **pad)
        ttk.Checkbutton(
            tunnel,
            text="Use game tunnel (game ports only)",
            variable=self.tunnel_var,
            command=self._on_tunnel_change,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=4)
        self.tunnel_hint = ttk.Label(
            tunnel,
            text="Off: direct connection. On: only the game ports use the tunnel.",
        )
        self.tunnel_hint.grid(row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 4))

        self.pack_name_label = ttk.Label(tunnel, text="New player name")
        self.pack_name_label.grid(row=2, column=0, sticky="w", padx=10, pady=6)
        self.pack_name_entry = ttk.Entry(tunnel, textvariable=self.pack_name_var, width=24)
        self.pack_name_entry.grid(row=2, column=1, sticky="ew", padx=10, pady=6)
        self.pack_btn = ttk.Button(
            tunnel, text="Create player pack", command=self._create_pack
        )
        self.pack_btn.grid(row=3, column=1, sticky="w", padx=10, pady=(0, 8))

        self.pack_dir_label = ttk.Label(tunnel, text="Player pack folder")
        self.pack_dir_label.grid(row=4, column=0, sticky="w", padx=10, pady=6)
        self.pack_dir_entry = ttk.Entry(tunnel, textvariable=self.pack_dir_var, width=28)
        self.pack_dir_entry.grid(row=4, column=1, sticky="ew", padx=10, pady=(6, 8))
        tunnel.columnconfigure(1, weight=1)

        hint = ttk.Label(
            form,
            text="Host mode: starts of-ps on this PC. Join mode: patch + connect only.",
        )
        hint.grid(row=4, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))

        # Reserve the action bar, then let the log fill everything left so it
        # stays tall enough to read (packing expand before the bar clips it).
        actions = ttk.Frame(self)
        actions.pack(side="bottom", fill="x", **pad)
        self.launch_btn = ttk.Button(
            actions, text="Launch game", command=self._launch_clicked
        )
        self.launch_btn.pack(side="left")
        ttk.Button(actions, text="Stop local server", command=self._stop_server).pack(
            side="left", padx=8
        )
        ttk.Button(
            actions, text="Config Manager", command=self._open_config_manager
        ).pack(side="left", padx=8)
        ttk.Button(
            actions, text="Restore game files", command=self._restore_content
        ).pack(side="left", padx=8)
        ttk.Button(actions, text="Quit", command=self._on_close).pack(side="right")

        log_frame = ttk.LabelFrame(self, text="Log")
        self.log_frame = log_frame
        log_frame.pack(side="top", fill="both", expand=True, **pad)
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical")
        self.log_text = tk.Text(
            log_frame,
            height=18,
            bg="#101418",
            fg="#c5d0d8",
            insertbackground="#c5d0d8",
            font=("DejaVu Sans Mono", 10),
            relief="flat",
            wrap="word",
            yscrollcommand=log_scroll.set,
        )
        log_scroll.configure(command=self.log_text.yview)
        self.log_text.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        log_scroll.pack(side="right", fill="y", padx=(0, 8), pady=8)
        self.log_text.configure(state="disabled")
    def _on_mode_change(self) -> None:
        local = self.mode.get() == "local"
        if local:
            current = self.host_var.get().strip()
            if current not in ("", "127.0.0.1", "localhost"):
                self._join_host = current
            self.host_var.set("127.0.0.1")
            self.host_entry.configure(state="disabled")
            self.adv_entry.configure(state="normal")
            self.host_label.configure(text="Client connects to")
            self.adv_label.configure(text="Advertise IP (for others)")
        else:
            self.host_entry.configure(state="normal")
            if self.host_var.get() in ("127.0.0.1", "localhost"):
                self.host_var.set(self._join_host or self.advertise_var.get() or core.guess_lan_ip())
            self.adv_entry.configure(state="disabled")
            self.host_label.configure(text="Server IP")
            self.adv_label.configure(text="Advertise IP (unused)")
        self._persist()
        if local:
            self.tunnel_frame.pack_forget()
        elif not self.tunnel_frame.winfo_ismapped():
            self.tunnel_frame.pack(fill="x", padx=16, pady=6, before=self.log_frame)
        self._on_tunnel_change()

    def _on_tunnel_change(self) -> None:
        local = self.mode.get() == "local"
        on = bool(self.tunnel_var.get())
        if not on:
            self.tunnel_hint.configure(
                text="Off: direct connection. On: only the game ports use the tunnel."
            )
        elif local:
            self.tunnel_hint.configure(
                text="Host listens on the tunnel. This PC's game still uses 127.0.0.1."
            )
        else:
            self.tunnel_hint.configure(
                text="The game lands on this PC. This PC encrypts the link to the server."
            )
        host_pack = on and local
        for widget in (
            self.pack_name_label,
            self.pack_name_entry,
            self.pack_btn,
            self.pack_dir_label,
            self.pack_dir_entry,
        ):
            if host_pack and widget in (
                self.pack_name_label,
                self.pack_name_entry,
                self.pack_btn,
            ):
                widget.grid()
            else:
                widget.grid_remove()

    def log(self, msg: str) -> None:
        def _append() -> None:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", msg.rstrip() + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        self.after(0, _append)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.launch_btn.configure(state="disabled" if busy else "normal")

    def _launch_clicked(self) -> None:
        if self._busy:
            return
        try:
            http_port = int(self.http_port_var.get().strip())
            game_port = int(self.game_port_var.get().strip())
        except ValueError:
            messagebox.showerror("Invalid port", "HTTP and game ports must be numbers.")
            return

        mode = self.mode.get()
        if mode == "local":
            client_host = "127.0.0.1"
            advertise = self.advertise_var.get().strip() or "127.0.0.1"
        else:
            client_host = self.host_var.get().strip()
            advertise = client_host
            if not client_host:
                messagebox.showerror("Missing IP", "Enter the server IP to join.")
                return

        self._persist()
        self._set_busy(True)
        threading.Thread(
            target=self._launch_worker,
            args=(mode, client_host, advertise, http_port, game_port),
            daemon=True,
        ).start()

    def _launch_worker(
        self,
        mode: str,
        client_host: str,
        advertise: str,
        http_port: int,
        game_port: int,
    ) -> None:
        try:
            wine = core.which_wine()
            if mode == "local":
                self.log("=== Host local server ===")
                core.stop_game_tunnel(log=self.log)
                core.disable_host_tunnel(log=self.log)
                self._server_proc = core.start_server(
                    advertise_ip=advertise,
                    http_port=http_port,
                    game_port=game_port,
                    log=self.log,
                    probe_host="127.0.0.1",
                )
                self.log(
                    f"Friends join {advertise} from their launcher. "
                    f"Open TCP 21011. Their game stays on 127.0.0.1."
                )
            else:
                self.log("=== Join external server ===")
                core.stop_game_tunnel(log=self.log)
                core.start_game_relay(
                    client_host,
                    http_port,
                    game_port,
                    log=self.log,
                )
                patch_host = "127.0.0.1"

            if mode == "local":
                patch_host = "127.0.0.1"
            core.patch_client(patch_host, http_port, log=self.log)
            # Redirect official HttpDNS leftovers to the same host the client uses.
            redir_host = patch_host
            core.build_redir(redir_host, http_port, game_port, log=self.log)
            self._game_proc = core.launch_game(
                host=redir_host,
                http_port=http_port,
                game_port=game_port,
                wine=wine,
                log=self.log,
            )
            self.log("Game started (Wine). This window stays open for Stop server / logs.")
        except Exception as exc:
            # Bind the text now: Python clears `exc` when the except block ends,
            # but the scheduled lambda runs later on the tk event loop.
            message = str(exc)
            self.log(f"ERROR: {message}")
            if self._server_proc is None:
                core.stop_game_tunnel(log=self.log)
                core.stop_game_relay(log=self.log)
            self.after(0, lambda msg=message: messagebox.showerror("Launch failed", msg))
        finally:
            self.after(0, lambda: self._set_busy(False))

    def _open_config_manager(self) -> None:
        root = os.path.dirname(os.path.abspath(__file__))
        script = os.path.join(root, "config_manager.sh")
        gui_py = os.path.join(root, "of-ps-main", "tools", "config_manager_gui.py")
        try:
            if os.path.isfile(script) and os.access(script, os.X_OK):
                subprocess.Popen([script], cwd=root, start_new_session=True)
            else:
                py = os.path.join(root, "of-ps-main", "venv", "bin", "python")
                if not os.path.isfile(py):
                    py = sys.executable
                subprocess.Popen(
                    [py, gui_py],
                    cwd=os.path.join(root, "of-ps-main"),
                    start_new_session=True,
                )
            self.log("Opened Config Manager (gacha / wish tree / flags).")
        except Exception as exc:
            messagebox.showerror("Config Manager", str(exc))

    def _create_pack(self) -> None:
        name = self.pack_name_var.get().strip()
        endpoint = self.advertise_var.get().strip()
        if not name:
            messagebox.showerror("Player pack", "Enter a player name.")
            return
        if not endpoint or endpoint.startswith("127."):
            messagebox.showerror(
                "Player pack",
                "Set Advertise IP to this server's public address first.",
            )
            return
        try:
            folder = core.create_player_pack(name, endpoint, log=self.log)
        except Exception as exc:
            self.log(f"ERROR: {exc}")
            messagebox.showerror("Player pack", str(exc))
            return
        messagebox.showinfo(
            "Player pack",
            f"Pack written to:\n{folder}\n\nThat player selects this folder when joining with the tunnel on.",
        )

    def _stop_server(self) -> None:
        try:
            http_port = int(self.http_port_var.get().strip() or "21000")
            game_port = int(self.game_port_var.get().strip() or "11033")
        except ValueError:
            http_port, game_port = 21000, 11033
        core.stop_server(http_port, game_port, log=self.log)
        core.stop_game_tunnel(log=self.log)
        core.stop_game_relay(log=self.log)
        self._server_proc = None
        self.log("Local server stop requested.")

    def _restore_content(self) -> None:
        import content_delivery

        if not messagebox.askyesno(
            "Restore game files",
            "Put back every file a content pack changed and remove files the pack added?",
        ):
            return
        try:
            count = content_delivery.restore(core.GAME_DIR)
        except content_delivery.ContentError as exc:
            self.log(f"ERROR: restore failed: {exc}")
            messagebox.showerror("Restore game files", str(exc))
            return
        if count == 0:
            self.log("No content-pack changes to restore.")
        else:
            self.log(f"Restored {count} game file(s) from the content backup.")


def main(argv: Optional[list[str]] = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="OverField launcher")
    parser.add_argument(
        "--clear-certs",
        "--clear-certificates",
        dest="clear_certs",
        action="store_true",
        help="Delete relay pins and the relay/login certs, then exit.",
    )
    parser.add_argument(
        "--restore-content",
        action="store_true",
        help="Put back game files changed by a content pack, then exit.",
    )
    args = parser.parse_args(argv)

    if args.clear_certs:
        core.clear_certificates()
        return
    if args.restore_content:
        import content_delivery

        try:
            count = content_delivery.restore(core.GAME_DIR)
        except content_delivery.ContentError as exc:
            print(f"ERROR: restore failed: {exc}")
            raise SystemExit(1)
        print("No content-pack changes to restore." if count == 0 else f"Restored {count} game file(s).")
        return

    app = LauncherApp()
    app.mainloop()


if __name__ == "__main__":
    main()
