from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from .client import LifeOSClient, LifeOSConnectionError


WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
VK_SPACE = 0x20
VK_LWIN = 0x5B
VK_H = 0x48
KEYEVENTF_KEYUP = 0x0002
HOTKEY_ID = 0xB051
POLL_MS = 50
PROMPT_POLL_MS = 5 * 60 * 1000
ALERT_POLL_MS = 4000


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("lPrivate", wintypes.DWORD),
    ]


class SidecarPreferences:
    def __init__(self) -> None:
        root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LifeOS"
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "sidecar.json"
        self.data = {
            "proactive_prompts": True,
            "speak_replies": False,
            "voice_typing_acknowledged": False,
        }
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, json.JSONDecodeError):
            pass

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def set(self, key: str, value) -> None:
        self.data[key] = value
        try:
            self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except OSError:
            pass


class LifeOSSidecar:
    def __init__(self, client: LifeOSClient | None = None) -> None:
        if sys.platform != "win32":
            raise RuntimeError("The Windows sidecar can only run on Windows.")

        self.client = client or LifeOSClient()
        self.preferences = SidecarPreferences()
        self.root = tk.Tk()
        self.root.title("Life OS Assistant")
        self.root.attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.root.minsize(360, 520)

        self.user32 = ctypes.windll.user32
        self.kernel32 = ctypes.windll.kernel32
        # Only the main thread may touch the window; workers hand their updates over here.
        self.ui: queue.SimpleQueue = queue.SimpleQueue()
        self.nudge: dict | None = None
        self.proposal_id: int | None = None
        self.attached: str | None = None
        self.speech: subprocess.Popen | None = None
        self.server_online = False

        self._configure_geometry()
        self._build_ui()
        self._register_hotkey()

        self.root.after(300, self._poll_hotkey)
        self.root.after(600, self._initial_refresh)
        self.root.after(PROMPT_POLL_MS, self._poll_prompts)
        self.last_alert: int | None = None
        self.root.after(ALERT_POLL_MS, self._poll_alerts)

    def _configure_geometry(self) -> None:
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(430, max(360, screen_w // 4))
        height = max(620, screen_h - 80)
        height = min(height, screen_h - 20)
        x = screen_w - width - 12
        y = 10
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass

        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer)
        header.pack(fill="x")
        ttk.Label(header, text="Life OS Assistant", font=("Segoe UI", 15, "bold")).pack(side="left")
        self.status_label = ttk.Label(header, text="Connecting…")
        self.status_label.pack(side="right")

        ttk.Label(
            outer,
            text="Ctrl + Alt + Space shows/hides this panel from anywhere.",
            foreground="#666666",
        ).pack(fill="x", pady=(2, 10))

        self.prompt_frame = ttk.LabelFrame(outer, text="Worth knowing", padding=8)
        self.prompt_label = ttk.Label(self.prompt_frame, text="", wraplength=370, justify="left")
        self.prompt_label.pack(fill="x")
        prompt_buttons = ttk.Frame(self.prompt_frame)
        prompt_buttons.pack(fill="x", pady=(6, 0))
        self.nudge_do = ttk.Button(prompt_buttons, text="Do this", command=self._accept_nudge)
        self.nudge_do.pack(side="left")
        ttk.Button(prompt_buttons, text="Dismiss", command=self._dismiss_nudge).pack(side="left", padx=(6, 0))

        self.chat = tk.Text(
            outer,
            wrap="word",
            height=18,
            state="disabled",
            font=("Segoe UI", 10),
            relief="flat",
            padx=8,
            pady=8,
        )
        self.chat.pack(fill="both", expand=True, pady=(8, 8))
        self.chat.tag_configure("assistant", spacing1=4, spacing3=8)
        self.chat.tag_configure("user", justify="right", spacing1=4, spacing3=8)

        self.approval = ttk.Frame(outer)
        ttk.Button(self.approval, text="Go ahead", command=self._approve).pack(side="left")
        ttk.Button(self.approval, text="Not now", command=self._reject).pack(side="left", padx=(6, 0))

        self.controls = controls = ttk.Frame(outer)
        controls.pack(fill="x")

        self.input_var = tk.StringVar()
        self.entry = ttk.Entry(controls, textvariable=self.input_var)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _event: self.send_current())

        self.mic_button = ttk.Button(controls, text="🎙 Talk", command=self.start_voice_typing)
        self.mic_button.pack(side="left", padx=(6, 0))

        ttk.Button(controls, text="Send", command=self.send_current).pack(side="left", padx=(6, 0))

        options = ttk.Frame(outer)
        options.pack(fill="x", pady=(8, 0))
        self.attach_button = ttk.Button(options, text="Attach copied text", command=self._toggle_attachment)
        self.attach_button.pack(side="right")

        self.proactive_var = tk.BooleanVar(value=bool(self.preferences.get("proactive_prompts", True)))
        ttk.Checkbutton(
            options,
            text="Proactive prompts",
            variable=self.proactive_var,
            command=self._save_options,
        ).pack(side="left")

        self.speak_var = tk.BooleanVar(value=bool(self.preferences.get("speak_replies", False)))
        ttk.Checkbutton(
            options,
            text="Speak replies",
            variable=self.speak_var,
            command=self._save_options,
        ).pack(side="left", padx=(10, 0))

        footer = ttk.Frame(outer)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Open dashboard", command=lambda: webbrowser.open(self.client.base_url)).pack(side="left")
        ttk.Button(footer, text="Hide", command=self.hide).pack(side="left", padx=(6, 0))
        ttk.Button(footer, text="Quit sidecar", command=self.quit).pack(side="right")

        ttk.Label(
            outer,
            text="Voice button uses Windows Voice Typing (Win+H). Life OS does not store raw chat transcripts.",
            foreground="#666666",
            wraplength=390,
            justify="left",
        ).pack(fill="x", pady=(8, 0))

    def _save_options(self) -> None:
        self.preferences.set("proactive_prompts", bool(self.proactive_var.get()))
        self.preferences.set("speak_replies", bool(self.speak_var.get()))

    def _register_hotkey(self) -> None:
        ok = self.user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT, VK_SPACE)
        if not ok:
            self._append(
                "assistant",
                "Global hotkey could not be registered. The sidecar still works from its window.",
            )

    def _poll_hotkey(self) -> None:
        msg = MSG()
        while self.user32.PeekMessageW(ctypes.byref(msg), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE):
            if msg.wParam == HOTKEY_ID:
                self.toggle()
        while not self.ui.empty():
            self.ui.get()()
        self.root.after(POLL_MS, self._poll_hotkey)

    def _initial_refresh(self) -> None:
        self._run_background(self._refresh_status, True)

    def _poll_prompts(self) -> None:
        self._run_background(self._refresh_status, False)
        self.root.after(PROMPT_POLL_MS, self._poll_prompts)

    def _poll_alerts(self) -> None:
        self._run_background(self._fetch_alerts)
        self.root.after(ALERT_POLL_MS, self._poll_alerts)

    def _fetch_alerts(self) -> None:
        try:
            found = self.client.alerts(self.last_alert or 0)
        except LifeOSConnectionError:
            return
        fresh = found if self.last_alert is not None else []  # do not replay what happened before opening
        self.last_alert = max([self.last_alert or 0, *(a["id"] for a in found)])
        for a in fresh:
            self.ui.put(lambda a=a: self._show_alert(a))

    def _show_alert(self, a: dict) -> None:
        self._append("assistant", f"{a.get('title', '')}\n{a.get('body', '')}")
        if a.get("kind") == "phone" or self.root.state() == "withdrawn":
            # Visible at once, without taking the keyboard from what you are doing.
            self.root.deiconify()
            self.root.attributes("-topmost", True)
        if self.speak_var.get():
            self._speak_async(f"{a.get('title', '')}. {a.get('body', '')}")

    def _refresh_status(self, initial: bool) -> None:
        try:
            health = self.client.health()
            # The server applies quiet hours, focus sessions and the daily limit.
            nudge = self.client.next_nudge() if self.preferences.get("proactive_prompts", True) else None
        except LifeOSConnectionError:
            self.ui.put(self._set_offline)
            return

        self.ui.put(lambda: self._set_online(health, nudge, initial))

    def _set_offline(self) -> None:
        self.server_online = False
        self.status_label.configure(text="Server offline")
        self.prompt_frame.pack_forget()

    def _set_online(self, health: dict, nudge: dict | None, initial: bool) -> None:
        self.server_online = True
        self.status_label.configure(text=f"v{health.get('version', '?')} · local")
        if nudge:
            self.nudge = nudge
            self.prompt_label.configure(text=nudge.get("message", ""))
            self.nudge_do.configure(state="normal" if nudge.get("say") else "disabled")
            self.prompt_frame.pack(fill="x", pady=(0, 2), before=self.chat)
            # Raise the panel without taking the keyboard away from whatever is being typed.
            if self.root.state() == "withdrawn":
                self.root.deiconify()
            if self.speak_var.get():
                self._speak_async(nudge.get("message", ""))
        elif initial and self.root.state() != "withdrawn":
            self.entry.focus_set()

    def _hide_nudge(self) -> dict | None:
        nudge, self.nudge = self.nudge, None
        self.prompt_frame.pack_forget()
        return nudge

    def _accept_nudge(self) -> None:
        nudge = self._hide_nudge()
        if nudge and nudge.get("say"):
            self._submit(str(nudge["say"]))

    def _dismiss_nudge(self) -> None:
        nudge = self._hide_nudge()
        if nudge:
            self._run_background(self._quietly, lambda: self.client.dismiss_nudge(nudge["id"]))

    @staticmethod
    def _quietly(call) -> None:
        try:
            call()
        except LifeOSConnectionError:
            pass

    def _toggle_attachment(self) -> None:
        """The clipboard is read only when this button is pressed, and sent with one message."""
        if self.attached:
            self.attached = None
        else:
            try:
                self.attached = self.root.clipboard_get()[:20000]
            except tk.TclError:
                self._append("assistant", "Copy some text first, then press this again.")
                return
        self.attach_button.configure(text=f"Remove {len(self.attached)} characters" if self.attached else "Attach copied text")

    def _show_approval(self, proposal_id: int | None) -> None:
        self.proposal_id = proposal_id
        if proposal_id is None:
            self.approval.pack_forget()
        else:
            self.approval.pack(fill="x", pady=(0, 8), before=self.controls)

    def _approve(self) -> None:
        proposal_id = self.proposal_id
        self._show_approval(None)
        if proposal_id is not None:
            self._busy()
            self._run_background(self._call, lambda: self.client.approve(proposal_id))

    def _reject(self) -> None:
        proposal_id = self.proposal_id
        self._show_approval(None)
        if proposal_id is not None:
            self._run_background(self._quietly, lambda: self.client.reject(proposal_id))
            self._append("assistant", "Left everything as it was.")

    def _append(self, role: str, text: str) -> None:
        self.chat.configure(state="normal")
        prefix = "Life OS: " if role == "assistant" else "You: "
        self.chat.insert("end", prefix + text.strip() + "\n", role)
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def send_current(self) -> None:
        text = self.input_var.get().strip()
        if text:
            self.input_var.set("")
            self._submit(text)

    def _submit(self, text: str) -> None:
        self._stop_speaking()
        self._append("user", text)
        attached = self.attached
        if attached:
            self._toggle_attachment()
        self._show_approval(None)
        self._busy()
        self._run_background(self._call, lambda: self.client.say(text, selected_text=attached))

    def _busy(self) -> None:
        self.entry.configure(state="disabled")
        self.mic_button.configure(state="disabled")
        self.status_label.configure(text="Working…")

    def _call(self, request) -> None:
        proposal_id = None
        try:
            result = request()
            reply = str(result.get("reply") or "Done.")
            proposal = result.get("proposal") or {}
            if proposal.get("status") == "pending":
                proposal_id = proposal["id"]
        except (LifeOSConnectionError, ValueError) as exc:
            reply = f"That didn't work: {exc}"
        self.ui.put(lambda: self._finish_reply(reply, proposal_id))

    def _finish_reply(self, reply: str, proposal_id: int | None = None) -> None:
        self._append("assistant", reply)
        self._show_approval(proposal_id)
        self.entry.configure(state="normal")
        self.mic_button.configure(state="normal")
        self.status_label.configure(text="local")
        self.entry.focus_set()
        if self.speak_var.get():
            self._speak_async(reply)

    def _stop_speaking(self) -> None:
        speech, self.speech = self.speech, None
        if speech and speech.poll() is None:
            speech.kill()

    def start_voice_typing(self) -> None:
        if not self.preferences.get("voice_typing_acknowledged", False):
            accepted = messagebox.askokcancel(
                "Windows Voice Typing",
                "This button opens Windows Voice Typing (Win+H). Depending on your Windows speech settings, Microsoft may process speech online.\n\nLife OS receives only the resulting text and does not store the raw assistant transcript. Continue?",
                parent=self.root,
            )
            if not accepted:
                return
            self.preferences.set("voice_typing_acknowledged", True)

        self.show()
        self.entry.focus_force()
        self.root.update_idletasks()
        self.root.after(150, self._send_win_h)

    def _send_win_h(self) -> None:
        self.user32.keybd_event(VK_LWIN, 0, 0, 0)
        self.user32.keybd_event(VK_H, 0, 0, 0)
        self.user32.keybd_event(VK_H, 0, KEYEVENTF_KEYUP, 0)
        self.user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)

    def _speak_async(self, text: str) -> None:
        if not text.strip():
            return

        self._stop_speaking()

        def worker() -> None:
            # Text travels on stdin, never inside the command, so a reply cannot become code.
            command = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$s.Rate = 0; "
                "$s.Speak([Console]::In.ReadToEnd())"
            )
            encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
            try:
                self.speech = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.speech.communicate(text[:900].encode("mbcs", "replace"), timeout=90)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _run_background(self, fn, *args) -> None:
        threading.Thread(target=fn, args=args, daemon=True).start()

    def show(self) -> None:
        self._stop_speaking()
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.entry.focus_force()

    def hide(self) -> None:
        self.root.withdraw()

    def toggle(self) -> None:
        if self.root.state() == "withdrawn":
            self.show()
        else:
            self.hide()

    def quit(self) -> None:
        try:
            self.user32.UnregisterHotKey(None, HOTKEY_ID)
        except Exception:
            pass
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    if sys.platform != "win32":
        print("Life OS Windows sidecar requires Windows.", file=sys.stderr)
        return 1
    app = LifeOSSidecar()
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
