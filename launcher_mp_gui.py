#!/usr/bin/env python3
"""Local multiplayer test launcher (separate from the main OverField launcher).

Starts one of-ps instance and N Wine clients, each in its own Wine prefix, so
you can exercise multiplayer on a single machine with different accounts.
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import List, Optional

import launcher_core as core


class MultiplayerTestApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("OverField Multiplayer Test")
        self.minsize(600, 560)
        self.geometry("680x600")
        self.configure(bg="#1a1f24")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._busy = False
        self._server_started = False
        self._game_procs: List[object] = []
        self._next_slot = 1

        self.http_port_var = tk.StringVar(value="21000")
        self.game_port_var = tk.StringVar(value="11033")
        self.clients_var = tk.StringVar(value="2")
        self.host_var = tk.StringVar(value="127.0.0.1")

        self._build()
        self.log("Multiplayer test launcher (single-machine).")
        self.log("Each client uses ~/.wine-of-mp/clientN — log in with different accounts.")
        self.log("Shared of-ps server; press Start to bring up server + clients.")
        self.after(50, self._focus_window)

    def _focus_window(self) -> None:
        try:
            self.lift()
            self.attributes("-topmost", True)
            self.after(200, lambda: self.attributes("-topmost", False))
            self.focus_force()
        except tk.TclError:
            pass

    def _on_close(self) -> None:
        if self._busy:
            if not messagebox.askyesno("Busy", "A launch is in progress. Quit anyway?"):
                return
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
        style.configure("TButton", padding=8)

        head = ttk.Frame(self)
        head.pack(fill="x", **pad)
        tk.Label(
            head,
            text="OVERFIELD MP TEST",
            font=("DejaVu Sans", 20, "bold"),
            fg="#e0a86a",
            bg="#1a1f24",
        ).pack(anchor="w")
        tk.Label(
            head,
            text="Single-machine multiplayer — separate from the main launcher",
            font=("DejaVu Sans", 10),
            fg="#8a9aa6",
            bg="#1a1f24",
        ).pack(anchor="w")

        form = ttk.LabelFrame(self, text="Local test setup")
        form.pack(fill="x", **pad)

        ttk.Label(form, text="Server bind / redirect").grid(
            row=0, column=0, sticky="w", padx=10, pady=6
        )
        ttk.Entry(form, textvariable=self.host_var, width=22).grid(
            row=0, column=1, sticky="w", padx=10, pady=6
        )

        ttk.Label(form, text="HTTP port").grid(row=1, column=0, sticky="w", padx=10, pady=6)
        ttk.Entry(form, textvariable=self.http_port_var, width=10).grid(
            row=1, column=1, sticky="w", padx=10, pady=6
        )
        ttk.Label(form, text="Game port").grid(row=2, column=0, sticky="w", padx=10, pady=6)
        ttk.Entry(form, textvariable=self.game_port_var, width=10).grid(
            row=2, column=1, sticky="w", padx=10, pady=6
        )
        ttk.Label(form, text="Clients to launch").grid(
            row=3, column=0, sticky="w", padx=10, pady=6
        )
        ttk.Entry(form, textvariable=self.clients_var, width=10).grid(
            row=3, column=1, sticky="w", padx=10, pady=6
        )
        ttk.Label(
            form,
            text="Tip: use account names like mp1 / mp2 (created on first login).",
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))
        form.columnconfigure(1, weight=1)

        actions = ttk.Frame(self)
        actions.pack(fill="x", **pad)
        self.start_btn = ttk.Button(
            actions, text="Start server + clients", command=self._start_clicked
        )
        self.start_btn.pack(side="left")
        self.add_btn = ttk.Button(
            actions, text="Add another client", command=self._add_client_clicked
        )
        self.add_btn.pack(side="left", padx=8)
        ttk.Button(actions, text="Stop server", command=self._stop_server).pack(
            side="left", padx=8
        )
        ttk.Button(actions, text="Quit", command=self._on_close).pack(side="right")

        log_frame = ttk.LabelFrame(self, text="Log")
        log_frame.pack(fill="both", expand=True, **pad)
        self.log_text = tk.Text(
            log_frame,
            height=16,
            bg="#101418",
            fg="#c5d0d8",
            insertbackground="#c5d0d8",
            font=("DejaVu Sans Mono", 9),
            relief="flat",
            wrap="word",
        )
        self.log_text.pack(fill="both", expand=True, padx=8, pady=8)
        self.log_text.configure(state="disabled")

    def log(self, msg: str) -> None:
        def _append() -> None:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", msg.rstrip() + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        self.after(0, _append)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.start_btn.configure(state=state)
        self.add_btn.configure(state=state)

    def _ports(self) -> tuple[str, int, int]:
        host = self.host_var.get().strip() or "127.0.0.1"
        http_port = int(self.http_port_var.get().strip())
        game_port = int(self.game_port_var.get().strip())
        return host, http_port, game_port

    def _start_clicked(self) -> None:
        if self._busy:
            return
        try:
            host, http_port, game_port = self._ports()
            count = int(self.clients_var.get().strip())
        except ValueError:
            messagebox.showerror("Invalid input", "Ports and client count must be numbers.")
            return
        if count < 1 or count > 8:
            messagebox.showerror("Invalid input", "Client count must be between 1 and 8.")
            return

        self._set_busy(True)
        threading.Thread(
            target=self._start_worker,
            args=(host, http_port, game_port, count),
            daemon=True,
        ).start()

    def _start_worker(
        self, host: str, http_port: int, game_port: int, count: int
    ) -> None:
        try:
            wine = core.which_wine()
            self.log("=== Multiplayer local test ===")
            if not core.port_open("127.0.0.1", http_port):
                self.log("Starting of-ps…")
                core.start_server(
                    advertise_ip=host,
                    http_port=http_port,
                    game_port=game_port,
                    log=self.log,
                )
                self._server_started = True
            else:
                self.log(f"Server already up on :{http_port} — reusing it")
                self._server_started = True

            # Shared game binaries once; each Wine prefix gets its own hosts file.
            self.log("Patching shared client binaries → 127.0.0.1")
            core.patch_client("127.0.0.1", http_port, log=self.log)
            core.build_redir("127.0.0.1", http_port, game_port, log=self.log)

            self._next_slot = 1
            self._game_procs.clear()
            for slot in range(1, count + 1):
                self.log(f"--- Launching client {slot} ---")
                proc = core.launch_mp_game(
                    slot,
                    host="127.0.0.1",
                    http_port=http_port,
                    game_port=game_port,
                    wine=wine,
                    log=self.log,
                )
                self._game_procs.append(proc)
                self._next_slot = slot + 1
                self.log(
                    f"Client {slot}: log in as a unique account "
                    f"(e.g. mp{slot}) in the Wine window."
                )

            self.log(
                f"Done. {count} client(s) started. Prefixes under {core.mp_wineprefix_root()}"
            )
            self.log("Enter the same scene/channel on each account to see each other.")
        except Exception as exc:
            message = str(exc)
            self.log(f"ERROR: {message}")
            self.after(0, lambda msg=message: messagebox.showerror("MP launch failed", msg))
        finally:
            self.after(0, lambda: self._set_busy(False))

    def _add_client_clicked(self) -> None:
        if self._busy:
            return
        try:
            host, http_port, game_port = self._ports()
        except ValueError:
            messagebox.showerror("Invalid port", "HTTP and game ports must be numbers.")
            return
        if not self._server_started and not core.port_open("127.0.0.1", http_port):
            messagebox.showinfo(
                "Server not running",
                "Start server + clients first (or start the main launcher server).",
            )
            return

        slot = self._next_slot
        self._set_busy(True)
        threading.Thread(
            target=self._add_worker,
            args=(slot, http_port, game_port),
            daemon=True,
        ).start()

    def _add_worker(self, slot: int, http_port: int, game_port: int) -> None:
        try:
            self.log(f"--- Launching extra client {slot} ---")
            proc = core.launch_mp_game(
                slot,
                host="127.0.0.1",
                http_port=http_port,
                game_port=game_port,
                log=self.log,
            )
            self._game_procs.append(proc)
            self._next_slot = slot + 1
            self.log(f"Client {slot}: use a unique login (e.g. mp{slot}).")
        except Exception as exc:
            message = str(exc)
            self.log(f"ERROR: {message}")
            self.after(0, lambda msg=message: messagebox.showerror("Client launch failed", msg))
        finally:
            self.after(0, lambda: self._set_busy(False))

    def _stop_server(self) -> None:
        try:
            http_port = int(self.http_port_var.get().strip() or "21000")
            game_port = int(self.game_port_var.get().strip() or "11033")
        except ValueError:
            http_port, game_port = 21000, 11033
        core.stop_server(http_port, game_port, log=self.log)
        self._server_started = False
        self.log("Local server stop requested (Wine clients left running).")


def main() -> None:
    app = MultiplayerTestApp()
    app.mainloop()


if __name__ == "__main__":
    main()
