"""
AI Robot Control System - Headless GUI Mode
Camera feed and text input are handled entirely by the GUI (gui.py / ai_panel.py).
This module exposes AISession for embedding into the Robox tkinter application.
"""

import cv2
import json
import time
import os
import sys
import threading
from openai import OpenAI
from api_key import get_openrouter_key  # key lives in robot-config, not in code

from vision_utils import (
    load_calibration, undistort_image, find_workspace,
    detect_qr_codes, detect_colored_cubes
)
from ai_controller import AIRobotActionGenerator
from voice_input import VoiceInput
from voice_output import VoiceOutput


BASE_DIR            = "/home/armbot/armbot/src/AI"
ROBOT_ACTIONS_FILE  = os.path.join(BASE_DIR, "robot_actions.json")
OBJECTS_FILE        = os.path.join(BASE_DIR, "workspace_objects.json")
CALIBRATION_FILE    = os.path.join(BASE_DIR, "camera_calibration_data.npz")

os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = "hide"

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=get_openrouter_key(),
    default_headers={
        "HTTP-Referer": "http://localhost:3000",
        "X-Title": "robox Robot AI"
    }
)


def save_objects(objects, filename=OBJECTS_FILE):
    """Save detected objects to JSON file at fixed absolute path."""
    with open(filename, 'w') as f:
        json.dump({
            'timestamp':     time.strftime('%Y-%m-%d %H:%M:%S'),
            'total_objects': len(objects),
            'objects':       objects
        }, f, indent=4)
    return filename


class AISession:
    """
    Self-contained AI session used by the GUI.
    The GUI calls:
      - get_frame()         → latest BGR numpy frame (or None)
      - send_command(text)  → process a text command, returns log lines via log_cb
      - trigger_voice()     → start voice capture, then process result
      - shutdown()          → release resources
    """

    def __init__(self, log_cb):
        """
        log_cb(message: str) is called from a background thread whenever
        there is output to display. The GUI must post it to the main thread.
        """
        self.log_cb   = log_cb
        self._running = False

        # ── Camera ────────────────────────────────────────────────────────────
        self.cam_mtx, self.dist = load_calibration(CALIBRATION_FILE)
        self.cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH,  2560)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1440)
        self.cap.set(cv2.CAP_PROP_FPS,          30)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE,   1)
        if not self.cap.isOpened():
            raise RuntimeError("Camera could not be opened")

        self._running       = True
        self._latest_frame  = None   # BGR numpy array, updated by _frame_loop
        self.last_detections = []    # shared with ai_panel camera overlay
        self.status_text    = ""     # shared with ai_panel camera overlay

        self._frame_thread = threading.Thread(target=self._frame_loop, daemon=True)
        self._frame_thread.start()

        # ── AI ────────────────────────────────────────────────────────────────
        self.action_generator = AIRobotActionGenerator(client)

        # ── Voice input ───────────────────────────────────────────────────────
        try:
            self.voice_input   = VoiceInput()
            self.voice_enabled = True
            self.log_cb("✓ Voice input ready")
        except Exception as e:
            self.voice_input   = None
            self.voice_enabled = False
            self.log_cb(f"⚠️ Voice input disabled: {e}")

        # ── Voice output (TTS) ────────────────────────────────────────────────
        try:
            self.voice_output = VoiceOutput(rate="-5%", volume="+0%")
            self.log_cb("✓ Text-to-speech ready")
        except Exception as e:
            self.voice_output = None
            self.log_cb(f"⚠️ TTS disabled: {e}")

        self.log_cb("🤖 AI session ready. Type a command below.")

    # -------------------------------------------------------------------------
    # Camera
    # -------------------------------------------------------------------------

    def _frame_loop(self):
        """Continuously grab frames so get_frame() is always fresh."""
        while self._running:
            ret, frame = self.cap.read()
            if ret:
                self._latest_frame = frame
            time.sleep(0.03)   # ~30 fps

    def get_frame(self):
        """Return the latest raw BGR frame, or None."""
        return self._latest_frame

    # -------------------------------------------------------------------------
    # Workspace capture (uses latest frame)
    # -------------------------------------------------------------------------

    def _capture_workspace(self):
        frame = self._latest_frame
        if frame is None:
            return None, None, None

        undist, _, _ = undistort_image(frame, self.cam_mtx, self.dist)
        workspace    = find_workspace(undist)

        if workspace:
            x, y, w, h, px = workspace
            roi   = undist[y:y + h, x:x + w].copy()
            qrs   = detect_qr_codes(roi.copy(), px, x, y)
            cubes = detect_colored_cubes(roi.copy(), px, x, y)
            objs  = sorted(qrs + cubes, key=lambda o: o['y_mm'])

            self.last_detections = objs   # keep for camera overlay

            json_file = save_objects(objs)
            self.action_generator.load_objects(json_file)
            return roi, objs, undist

        self.last_detections = []
        return None, None, undist

    # -------------------------------------------------------------------------
    # Response processing
    # -------------------------------------------------------------------------

    def _process_ai_response(self, ai_response):
        action_type = ai_response.get('action_type')

        def speak(text):
            if self.voice_output:
                self.voice_output.speak(text)

        if action_type == 'EXECUTE':
            robot_action = ai_response.get('robot_action')
            explanation  = robot_action.get('explanation')
            self.log_cb(f"\n✅ ACTION GENERATED!")
            self.log_cb(f"   {explanation}")
            self.log_cb(
                f"   Pick: {robot_action['source_object']} at "
                f"({robot_action['source_position']['x_mm']}, "
                f"{robot_action['source_position']['y_mm']})"
            )
            self.log_cb(f"   Place: {robot_action['target_object']} ({robot_action['target_type']})")
            speak(f"Action generated. {explanation}")
            # ← always save to the fixed absolute path
            file = self.action_generator.save_action_to_file(robot_action, ROBOT_ACTIONS_FILE)
            self.log_cb(f"✅ Saved to: {file}")

        elif action_type == 'EXECUTE_MULTIPLE':
            robot_actions       = ai_response.get('robot_actions', [])
            total               = ai_response.get('total_actions', len(robot_actions))
            overall_explanation = ai_response.get('overall_explanation', 'Multiple actions')
            self.log_cb(f"\n✅ MULTIPLE ACTIONS GENERATED! ({total} actions)")
            self.log_cb(f"   {overall_explanation}\n")
            speak(f"Generated {total} actions. {overall_explanation}")
            for i, action in enumerate(robot_actions, 1):
                self.log_cb(f"   Action {i}/{total}: {action.get('explanation')}")
                self.log_cb(
                    f"     Pick: {action['source_object']} at "
                    f"({action['source_position']['x_mm']}, "
                    f"{action['source_position']['y_mm']})"
                )
                if action['target_type'] == 'BIN':
                    self.log_cb(f"     Place in: {action['target_object']}")
                elif action['target_type'] == 'CUBE':
                    self.log_cb(f"     Stack on: {action['target_object']}")
                elif action['target_type'] == 'POSITION':
                    self.log_cb(
                        f"     Place at: ({action['target_position']['x_mm']}, "
                        f"{action['target_position']['y_mm']})"
                    )
            file = self.action_generator.save_action_to_file(robot_actions, ROBOT_ACTIONS_FILE)
            self.log_cb(f"✅ All {total} actions saved to: {file}")

        elif action_type == 'CLARIFICATION_NEEDED':
            question = ai_response.get('question')
            self.log_cb(f"\n❓ {question}")
            speak(question)
            if 'available_options' in ai_response:
                for opt in ai_response['available_options']:
                    self.log_cb(f"   • {opt}")
                speak("Options: " + ", ".join(ai_response['available_options']))

        elif action_type == 'DESCRIPTION':
            description = ai_response.get('description')
            self.log_cb(f"\n💡 {description}")
            speak(description)

        elif action_type == 'ERROR':
            error_msg = ai_response.get('error_message')
            self.log_cb(f"\n❌ {error_msg}")
            speak(f"Error: {error_msg}")

    # -------------------------------------------------------------------------
    # Public command interface
    # -------------------------------------------------------------------------

    def send_command(self, user_input):
        """Process a text command. Runs in a background thread — safe to call from GUI."""
        u = user_input.lower().strip()

        if any(w in u for w in ['quit', 'exit']):
            self.log_cb("👋 Use the Quit button to exit AI mode.")
            return

        if u == 'clear':
            self.action_generator.clear_history()
            self.log_cb("✅ Conversation history cleared")
            return

        self.status_text = "📸 Capturing workspace..."
        self.log_cb("📸 Capturing current workspace...")
        roi, dets, _ = self._capture_workspace()

        if roi is None:
            msg = "❌ Workspace not found. Ensure camera can see the workspace."
            self.log_cb(msg)
            self.status_text = "❌ Workspace not found"
            if self.voice_output:
                self.voice_output.speak(msg)
            return

        self.log_cb(f"✅ Detected {len(dets)} objects:")
        for o in dets:
            self.log_cb(f"   • {o['label']} at ({o['x_mm']:.1f}mm, {o['y_mm']:.1f}mm)")

        self.status_text = "🤖 AI processing..."
        self.log_cb("\n🤖 AI processing command...")
        if self.voice_output:
            self.voice_output.speak("Processing")

        ai_response = self.action_generator.generate_action_with_ai(user_input, roi)
        self._process_ai_response(ai_response)
        self.status_text = ""

    def trigger_voice(self):
        """Listen for a voice command and process it. Call from a background thread."""
        if not self.voice_enabled:
            self.log_cb("⚠️ Voice input is not available.")
            return

        self.status_text = "🎤 Listening..."
        self.log_cb("🎤 Listening...")
        if self.voice_output:
            self.voice_output.speak("Listening")

        user_input = self.voice_input.listen_and_transcribe()

        if not user_input or not user_input.strip():
            msg = "⚠️ No voice input detected. Try again."
            self.log_cb(msg)
            self.status_text = ""
            if self.voice_output:
                self.voice_output.speak(msg)
            return

        self.log_cb(f"🎤 Voice command: \"{user_input}\"")
        self.send_command(user_input)

    # -------------------------------------------------------------------------
    # Cleanup
    # -------------------------------------------------------------------------

    def shutdown(self):
        self._running = False
        if self.cap.isOpened():
            self.cap.release()
        if self.voice_output:
            self.voice_output.speak("Goodbye!")
        self.log_cb("👋 AI session closed.")
