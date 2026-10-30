"""Small daily-use control panel; closing it leaves the systemd collector running."""
from __future__ import annotations

import json
import queue
import re
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, ttk

from loldraft import ubuntu


def open_panel():
    root = tk.Tk()
    root.title("League Draft Lab Collector")
    root.geometry("780x660")
    root.minsize(640, 560)
    body = ttk.Frame(root, padding=22)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="League Draft Lab Collector", font=("Sans", 18, "bold")).pack(anchor="w")
    ttk.Label(body, text="Starts after Ubuntu sign-in. Closing this window does not stop downloads.",
              wraplength=700).pack(anchor="w", pady=(6, 18))
    service_text = tk.StringVar(value="Checking collector…")
    counts_text = tk.StringVar(value="")
    scope_text = tk.StringVar(value="")
    message = tk.StringVar(value="Choose the shared Windows database once, then validate your Riot key.")
    database_text = tk.StringVar(value="No database selected")
    ttk.Label(body, textvariable=service_text, font=("Sans", 12, "bold")).pack(anchor="w")
    ttk.Label(body, textvariable=counts_text).pack(anchor="w", pady=5)
    ttk.Label(body, textvariable=scope_text, wraplength=700).pack(anchor="w")
    ttk.Separator(body).pack(fill="x", pady=14)
    ttk.Label(body, text="Shared match database", font=("Sans", 11, "bold")).pack(anchor="w")
    ttk.Label(body, textvariable=database_text, wraplength=700).pack(anchor="w", pady=5)
    ttk.Label(body, text="Mount Windows in Files, then select the repo's data/matches.sqlite3. "
                        "The same matches and collection settings are used on both systems.",
              wraplength=700).pack(anchor="w")
    buttons = []
    events = queue.Queue()
    busy = False
    refreshing = False

    def safe(text):
        return re.sub(r"RGAPI-[0-9a-fA-F-]+", "[key redacted]", str(text))

    def task(function, success=None):
        nonlocal busy
        if busy:
            return
        busy = True
        for button in buttons:
            button.configure(state="disabled")
        message.set("Working…")

        def run():
            try:
                events.put(("task", function(), success))
            except ubuntu.SetupError as exc:
                events.put(("error", safe(exc), None))
            except Exception:
                events.put(("error", "Could not complete this action. Check the drive, network and setup.", None))
        threading.Thread(target=run, daemon=True).start()

    def choose_database():
        selected = filedialog.askopenfilename(parent=root, title="Choose the Windows match database",
                                              filetypes=[("League Draft Lab database", "matches.sqlite3")])
        if not selected:
            return

        def save():
            profile = ubuntu.describe_database(selected)  # Validate before stopping or replacing anything.
            ubuntu.service("stop", check=False)
            ubuntu.private_json(ubuntu.state_dir() / "ubuntu-collector.json", profile)
            if ubuntu.configuration().riot_key:
                ubuntu.service("restart")
            return profile

        def saved(profile):
            database_text.set(profile["database"])
            message.set("Shared database saved. Validate a Riot key below to begin collection.")
        task(save, saved)

    choose = ttk.Button(body, text="Choose Windows database…", command=choose_database)
    choose.pack(anchor="w", pady=8)
    buttons.append(choose)
    ttk.Separator(body).pack(fill="x", pady=10)
    ttk.Label(body, text="Riot API key", font=("Sans", 11, "bold")).pack(anchor="w")
    ttk.Label(body, text="Renew expired development keys in Riot's portal, then paste the new key here.",
              wraplength=700).pack(anchor="w", pady=4)
    key = tk.StringVar()
    entry = ttk.Entry(body, textvariable=key, show="•", width=55)
    entry.pack(fill="x", pady=5)

    def save_key():
        value = key.get().strip()

        def saved(_):
            key.set("")
            message.set("Riot accepted the key. Saved privately; background collection is starting.")
        task(lambda: ubuntu.save_renewed_key(value), saved)

    key_row = ttk.Frame(body)
    key_row.pack(fill="x", pady=5)
    ttk.Button(key_row, text="Open Riot portal", command=lambda: webbrowser.open(
        "https://developer.riotgames.com/")).pack(side="left")
    validate = ttk.Button(key_row, text="Validate key & start collecting", command=save_key)
    validate.pack(side="left", padx=8)
    buttons.append(validate)
    ttk.Label(body, text="The key stays in your private Ubuntu profile, outside the repository. "
                        "Windows and Ubuntu keep separate key profiles; a renewal can invalidate the other OS's saved key.",
              wraplength=700).pack(anchor="w", pady=5)
    actions = ttk.Frame(body)
    actions.pack(fill="x", pady=12)

    def start():
        def run():
            config, _, _ = ubuntu.selected_store(auto_mount=True)
            if not config.riot_key:
                raise ubuntu.SetupError("Paste and validate a Riot key first.")
            ubuntu.service("restart")
        task(run, lambda _: message.set("Background collection requested."))

    start_button = ttk.Button(actions, text="Start background", command=start)
    start_button.pack(side="left")
    pause = ttk.Button(actions, text="Pause collection", command=lambda: task(
        lambda: ubuntu.service("stop"), lambda _: message.set("Paused safely. Startup remains enabled for next sign-in.")))
    pause.pack(side="left", padx=8)
    buttons += [start_button, pause]

    def logs():
        def show(text):
            window = tk.Toplevel(root)
            window.title("Collector logs")
            field = tk.Text(window, width=100, height=25, wrap="word")
            field.pack(fill="both", expand=True)
            field.insert("1.0", safe(text))
            field.configure(state="disabled")
        task(lambda: ubuntu.command(["journalctl", "--user", "-u", ubuntu.UNIT,
                                     "-n", "80", "--no-pager"]).stdout, show)
    log_button = ttk.Button(actions, text="View logs", command=logs)
    log_button.pack(side="left")
    buttons.append(log_button)
    ttk.Label(body, textvariable=message, wraplength=700).pack(anchor="w", pady=6)
    ttk.Label(body, text="Collection only on Ubuntu. Training and draft analysis remain in the Windows app. "
                        "The 30-day analysis and 29-day training windows still apply.",
              wraplength=700).pack(anchor="w", pady=5)

    def refresh():
        nonlocal refreshing
        if not refreshing and not busy:
            refreshing = True

            def read():
                try:
                    events.put(("status", ubuntu.status(), None))
                except ubuntu.SetupError as exc:
                    events.put(("status_error", safe(exc), None))
                except Exception:
                    events.put(("status_error", "Collector unavailable. Run Setup-Ubuntu.sh if this persists.", None))
            threading.Thread(target=read, daemon=True).start()
        root.after(5000, refresh)

    def pump():
        nonlocal busy, refreshing
        try:
            while True:
                kind, result, callback = events.get_nowait()
                if kind.startswith("status"):
                    refreshing = False
                    if kind == "status_error":
                        service_text.set("Waiting for setup or data drive")
                        message.set(result)
                    else:
                        service_text.set("Background service: " + result["service"])
                        stats, scope = result["dataset"], result["scope"]
                        counts_text.set(f"Stored: {stats['stored_total']:,}  ·  Recent: {stats['matches']:,}  ·  "
                                        f"Training eligible: {stats['training_matches']:,} / 50,000")
                        scope_text.set(f"{scope['region']} · queue {scope['queue']} · seeds: {', '.join(scope['tiers'])}")
                        database_text.set(result["database"])
                        if result["service"] in ("activating", "failed"):
                            try:
                                wait = json.loads((ubuntu.state_dir() / "ubuntu-status.json").read_text(encoding="utf-8"))
                                message.set(safe(wait["message"]))
                            except (OSError, ValueError, KeyError):
                                pass
                else:
                    busy = False
                    for button in buttons:
                        button.configure(state="normal")
                    if kind == "error":
                        message.set(result)
                    elif callback:
                        callback(result)
        except queue.Empty:
            pass
        root.after(150, pump)
    root.after(150, pump)
    root.after(200, refresh)
    root.mainloop()
