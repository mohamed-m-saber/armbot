"""
ai_panel.py  —  Embedded AI chat + camera panel for the Robox GUI.

Usage inside gui.py:
    from ai_panel import AIPanel
    panel = AIPanel(top_area, log_queue)   # shown when AI mode is active
    panel.destroy()                         # called when another mode is selected
"""

import tkinter as tk
from tkinter import ttk
import threading
import queue
import time
import cv2
from PIL import Image as PILImage, ImageTk
import sys
import os
sys.path.insert(0, os.path.expanduser("~/armbot/src/AI"))

from vision_utils import undistort_image, find_workspace

class AIPanel(tk.Frame):
    """
    A full-area frame that contains:
      - Left  : live camera feed from AISession
      - Right : chat log + text input + voice button
    """

    def __init__(self, parent, log_queue, **kwargs):
        super().__init__(parent, bg="#EEEDED", **kwargs)
        self.log_queue  = log_queue   # shared log queue for the main output panel
        self._session   = None        # AISession (created after pack)
        self._running   = False
        self._msg_queue = queue.Queue()  # thread → main thread messages

        self._build_ui()
        self.pack(fill='both', expand=True)

        # Start session in background so the GUI stays responsive
        threading.Thread(target=self._start_session, daemon=True).start()

        # Poll for messages from background threads
        self._poll()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        # ── Left: camera ──────────────────────────────────────────────
        cam_frame = tk.Frame(self, bg="#1A1A2E", relief="solid", bd=1)
        cam_frame.pack(side='left', fill='both', expand=True, padx=(10,4), pady=10)

        cam_title = tk.Label(cam_frame, text="🎥  AI Camera Feed",
                             font=("Helvetica", 13, "bold"),
                             bg="#1A1A2E", fg="#7EC8E3")
        cam_title.pack(pady=(8, 4))

        self.camera_label = tk.Label(cam_frame, text="Starting camera...",
                                     bg="#1A1A2E", fg="#555577",
                                     font=("Helvetica", 11))
        self.camera_label.pack(fill='both', expand=True, padx=6, pady=(0,8))

        # ── Right: chat panel ──────────────────────────────────────────
        chat_frame = tk.Frame(self, bg="#EEEDED", width=340)
        chat_frame.pack(side='right', fill='y', padx=(4,10), pady=10)
        chat_frame.pack_propagate(False)

        chat_title = tk.Label(chat_frame, text="🤖  AI Chat",
                              font=("Helvetica", 13, "bold"),
                              bg="#EEEDED", fg="#404680")
        chat_title.pack(pady=(6, 4))

        # Chat log
        log_outer = tk.Frame(chat_frame, bg="#EEEDED")
        log_outer.pack(fill='both', expand=True)

        self.chat_log = tk.Text(log_outer, bg="#F7F7F7", fg="#222222",
                                font=("Helvetica", 10), wrap=tk.WORD,
                                relief="solid", bd=1, state=tk.DISABLED)
        sb = tk.Scrollbar(log_outer, orient=tk.VERTICAL, command=self.chat_log.yview)
        self.chat_log.configure(yscrollcommand=sb.set)
        self.chat_log.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')

        # Text tag colours
        self.chat_log.tag_config("user",  foreground="#2980B9", font=("Helvetica", 10, "bold"))
        self.chat_log.tag_config("ai",    foreground="#27AE60")
        self.chat_log.tag_config("warn",  foreground="#E67E22")
        self.chat_log.tag_config("error", foreground="#E74C3C")
        self.chat_log.tag_config("info",  foreground="#7F8C8D")

        # Input row
        input_frame = tk.Frame(chat_frame, bg="#EEEDED")
        input_frame.pack(fill='x', pady=(6, 0))

        self.input_var = tk.StringVar()
        self.input_entry = tk.Entry(input_frame, textvariable=self.input_var,
                                    font=("Helvetica", 11),
                                    bg="white", fg="#222222",
                                    relief="solid", bd=1)
        self.input_entry.pack(side='left', fill='x', expand=True, ipady=5, padx=(0,4))
        self.input_entry.bind("<Return>", self._on_send)
        self.input_entry.bind("<KP_Enter>", self._on_send)

        self.send_btn = tk.Button(input_frame, text="Send",
                                  font=("Helvetica", 10, "bold"),
                                  bg="#404680", fg="white",
                                  activebackground="#5055A0",
                                  relief="flat", padx=10,
                                  command=self._on_send)
        self.send_btn.pack(side='left')

        # Voice button
        self.voice_btn = tk.Button(chat_frame, text="🎤  Voice Command",
                                   font=("Helvetica", 10, "bold"),
                                   bg="#27AE60", fg="white",
                                   activebackground="#229954",
                                   relief="flat", pady=6,
                                   command=self._on_voice)
        self.voice_btn.pack(fill='x', pady=(4, 0))

        # Status bar
        self.status_var = tk.StringVar(value="Initialising AI session…")
        status_lbl = tk.Label(chat_frame, textvariable=self.status_var,
                              font=("Helvetica", 9, "italic"),
                              bg="#EEEDED", fg="#7F8C8D")
        status_lbl.pack(pady=(4, 0))

    # ------------------------------------------------------------------
    # Session startup (background thread)
    # ------------------------------------------------------------------

    def _start_session(self):
        try:
            # Correct path: src not scr
            ai_dir = os.path.expanduser("~/armbot/src/AI")

            # Add venv site-packages so all AI dependencies resolve
            import glob
            venv_site = os.path.expanduser("~/armbot_venv/lib")
            sp_dirs = glob.glob(os.path.join(venv_site, "python3*", "site-packages"))
            for d in sp_dirs:
                if d not in sys.path:
                    sys.path.insert(0, d)

            # Add AI source dir so ai_gui, vision_utils, etc. are importable
            if ai_dir not in sys.path:
                sys.path.insert(0, ai_dir)

            from ai_gui import AISession  # class lives in ai_gui.py

            self._session = AISession(log_cb=self._on_log)
            self._running = True
            self._msg_queue.put(("status", "✓ Ready — type a command or press Voice"))
            self._msg_queue.put(("enable_input", None))

            # Start camera display loop
            self._camera_loop()

        except Exception as e:
            self._msg_queue.put(("status", f"❌ Session error: {e}"))
            self._msg_queue.put(("log", f"❌ Failed to start AI session: {e}", "error"))

    def _camera_loop(self):
        """Continuously fetch frames from AISession and push to main thread."""
        while self._running and self._session:
            frame = self._session.get_frame()
            if frame is not None:
                try:
                    undist, _, _ = undistort_image(
                        frame, self._session.cam_mtx, self._session.dist
                    )
                    display = undist.copy()

                    workspace = find_workspace(undist)

                    if workspace:
                        x, y, w, h, px_per_mm = workspace
                        roi = undist[y:y + h, x:x + w]

                        # ── Warped-ROI thumbnail (top-left) ───────────────────
                        thumb = cv2.resize(roi, (320, 270))
                        display[0:270, 0:320] = thumb
                        cv2.rectangle(display, (0, 0), (320, 270), (0, 255, 255), 1)
                        cv2.putText(display, "Warped ROI", (5, 15),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)

                        # ── Detected objects panel ────────────────────────────
                        objects = getattr(self._session, 'last_detections', None)
                        if objects:
                            for i, obj in enumerate(objects):
                                label = obj.get('label', '?')
                                x_mm  = obj.get('x_mm', 0)
                                y_mm  = obj.get('y_mm', 0)
                                line  = f"{label}: ({x_mm:.1f}, {y_mm:.1f}) mm"
                                cv2.putText(display, line,
                                            (10, 290 + i * 28),
                                            cv2.FONT_HERSHEY_SIMPLEX, 0.65,
                                            (255, 0, 255), 2)
                        else:
                            cv2.putText(display, "No objects detected", (10, 290),
                                        cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                                        (0, 100, 255), 2)

                        # ── Status text ───────────────────────────────────────
                        status = getattr(self._session, 'status_text', '')
                        if status:
                            cv2.putText(display, status, (10, 50),
                                        cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                                        (0, 255, 255), 2)
                        else:
                            cv2.putText(display,
                                        "READY - type a command or press Voice",
                                        (10, 50),
                                        cv2.FONT_HERSHEY_SIMPLEX, 0.65,
                                        (0, 220, 0), 2)

                    else:
                        cv2.putText(display, "Workspace not found", (20, 40),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.75,
                                    (0, 0, 255), 2)

                    # ── Resize and push to Tkinter label ──────────────────────
                    h_f, w_f = display.shape[:2]
                    target_w  = 600
                    target_h  = int(h_f * target_w / w_f)
                    resized   = cv2.resize(display, (target_w, target_h))
                    rgb       = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
                    img       = PILImage.fromarray(rgb)
                    photo     = ImageTk.PhotoImage(img)
                    self._msg_queue.put(("frame", photo))

                except Exception:
                    pass

            time.sleep(0.04)  # ~25 fps

    # ------------------------------------------------------------------
    # Callbacks from background threads
    # ------------------------------------------------------------------

    def _on_log(self, message):
        """Called by AISession from a background thread."""
        # Classify message for colour tag
        tag = "ai"
        ml = message.lower()
        if message.startswith("⚠️") or message.startswith("⏱️"):
            tag = "warn"
        elif message.startswith("❌"):
            tag = "error"
        elif message.startswith("📸") or message.startswith("✓") or message.startswith("🤖"):
            tag = "info"
        self._msg_queue.put(("log", message, tag))
        # Also forward to the main output panel
        self.log_queue.put(("AI", "stdout", message))

    # ------------------------------------------------------------------
    # Main-thread poll loop
    # ------------------------------------------------------------------

    def _poll(self):
        try:
            while True:
                item = self._msg_queue.get_nowait()
                kind = item[0]

                if kind == "log":
                    _, text, tag = item
                    self._append_chat(text, tag)

                elif kind == "frame":
                    _, photo = item
                    # Keep a reference so GC doesn't destroy it
                    self.camera_label.configure(image=photo, text="")
                    self.camera_label.image = photo

                elif kind == "status":
                    self.status_var.set(item[1])

                elif kind == "enable_input":
                    self.input_entry.config(state=tk.NORMAL)
                    self.send_btn.config(state=tk.NORMAL)
                    self.voice_btn.config(state=tk.NORMAL)
                    self.input_entry.focus_set()

                elif kind == "disable_input":
                    self.input_entry.config(state=tk.DISABLED)
                    self.send_btn.config(state=tk.DISABLED)
                    self.voice_btn.config(state=tk.DISABLED)

        except queue.Empty:
            pass
        except tk.TclError:
            return  # widget destroyed

        self.after(40, self._poll)

    # ------------------------------------------------------------------
    # User interactions
    # ------------------------------------------------------------------

    def _on_send(self, event=None):
        text = self.input_var.get().strip()
        if not text or not self._session:
            return
        self.input_var.set("")
        self._append_chat(f"You: {text}", "user")
        self._msg_queue.put(("disable_input", None))
        self.status_var.set("⏳ Processing…")
        threading.Thread(target=self._run_command, args=(text,), daemon=True).start()

    def _on_voice(self):
        if not self._session:
            return
        self._msg_queue.put(("disable_input", None))
        self.status_var.set("🎤 Listening…")
        self._append_chat("🎤 Voice input activated…", "info")
        threading.Thread(target=self._run_voice, daemon=True).start()

    def _run_command(self, text):
        try:
            self._session.send_command(text)
        except Exception as e:
            self._msg_queue.put(("log", f"❌ Command error: {e}", "error"))
        finally:
            self._msg_queue.put(("status", "✓ Ready"))
            self._msg_queue.put(("enable_input", None))

    def _run_voice(self):
        try:
            self._session.trigger_voice()
        except Exception as e:
            self._msg_queue.put(("log", f"❌ Voice error: {e}", "error"))
        finally:
            self._msg_queue.put(("status", "✓ Ready"))
            self._msg_queue.put(("enable_input", None))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _append_chat(self, text, tag="ai"):
        try:
            self.chat_log.config(state=tk.NORMAL)
            self.chat_log.insert(tk.END, text + "\n", tag)
            self.chat_log.see(tk.END)
            self.chat_log.config(state=tk.DISABLED)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def destroy(self):
        self._running = False
        if self._session:
            threading.Thread(target=self._session.shutdown, daemon=True).start()
            self._session = None
        super().destroy()
