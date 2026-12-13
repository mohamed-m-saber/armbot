"""
Text-to-Speech Output Module
Provides voice output for AI responses using edge-tts
"""
import asyncio
import threading
import os
import edge_tts

EDGE_VOICE = "en-US-JennyNeural"

class VoiceOutput:
    """Handles text-to-speech output for AI responses"""

    def __init__(self, rate="-8%", pitch="+0Hz", volume="+0%"):
        """
        Initialize TTS engine using edge-tts

        Args:
            rate: Speech rate offset, e.g. "-8%" or "+10%"
            pitch: Pitch offset, e.g. "+0Hz" or "+5Hz"
            volume: Volume offset, e.g. "+0%" or "+10%"
        """
        self.voice = EDGE_VOICE
        self.rate = rate
        self.pitch = pitch
        self.volume = volume
        self.is_speaking = False

        print(f"✓ TTS initialized with voice: {self.voice}")

    # ── Internal helpers ──────────────────────────────────────────────────────

    async def _synthesize(self, text, output_path):
        """Save speech to an MP3 file asynchronously."""
        communicate = edge_tts.Communicate(
            text, self.voice, rate=self.rate, pitch=self.pitch, volume=self.volume
        )
        await communicate.save(output_path)

    def _speak_threaded(self, text):
        """Synthesize and play audio in a background thread."""
        self.is_speaking = True
        tmp = "_tts_tmp.mp3"
        try:
            asyncio.run(self._synthesize(text, tmp))
            if os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                # Cross-platform playback
                import subprocess, sys
                if sys.platform == "win32":
                    subprocess.run(["powershell", "-c",
                                    f"(New-Object Media.SoundPlayer).PlaySync()"],
                                   check=False)
                    # fallback: use the default associated player
                    os.startfile(tmp)
                elif sys.platform == "darwin":
                    subprocess.run(["afplay", tmp], check=False)
                else:  # Linux
                    subprocess.run(["mpg123", "-q", tmp], check=False)
        except Exception as e:
            print(f"❌ TTS error: {e}")
        finally:
            self.is_speaking = False

    # ── Public API ────────────────────────────────────────────────────────────

    def speak(self, text, wait=False):
        """
        Speak the given text.

        Args:
            text: Text to speak
            wait: If True, block until speech is complete
        """
        if not text or not text.strip():
            return

        if wait:
            self._speak_threaded(text)          # runs on the calling thread
        else:
            t = threading.Thread(target=self._speak_threaded, args=(text,))
            t.daemon = True
            t.start()

    def stop(self):
        """Stop current speech (marks flag; actual interrupt depends on player)."""
        self.is_speaking = False

    def set_rate(self, rate: str):
        """Change speech rate, e.g. '-10%' or '+5%'."""
        self.rate = rate

    def set_volume(self, volume: str):
        """Change volume offset, e.g. '+10%' or '-5%'."""
        self.volume = volume

    def set_pitch(self, pitch: str):
        """Change pitch offset, e.g. '+5Hz'."""
        self.pitch = pitch

    def save_to_file(self, text, output_path="output.mp3"):
        """
        Save speech to an MP3 file without playing it.

        Returns True on success, False on failure.
        """
        try:
            asyncio.run(self._synthesize(text, output_path))
            if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                print(f"✅ Saved: {output_path}")
                return True
            print("❌ File empty or missing")
            return False
        except Exception as e:
            print(f"❌ Error: {e}")
            return False


# ── Quick test ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Testing Voice Output…")
    tts = VoiceOutput()

    tts.speak("Hello! I am your robot assistant. I can now speak my responses!", wait=True)

    print("✓ Voice output test complete")
