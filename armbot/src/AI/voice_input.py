"""
Voice Input Module - SpeechRecognition (Google Web Speech API)
- Live voice indicator bar
- Waits for speech (no false triggers)
- Stops only after silence AFTER speech
- Built-in noise reduction
"""
import speech_recognition as sr
import numpy as np
import sounddevice as sd
import io
from scipy.io.wavfile import write as wav_write

class VoiceInput:
    def __init__(self, language="en-US", sample_rate=48000):
        self.language    = language
        self.target_sr   = sample_rate   # wanted rate
        self.sr          = sample_rate   # rate of the open stream
        self.recognizer  = sr.Recognizer()
        self.recognizer.pause_threshold        = 1.2
        self.recognizer.energy_threshold       = 300
        self.recognizer.dynamic_energy_threshold = True
        print("🎤 Google Speech Recognition ready")

    # ----------------------------------------------------
    def set_language(self, language):
        self.language = language
        print(f"🌐 Language set to: {language}")

    # ----------------------------------------------------
    @staticmethod
    def _server_devices():
        """PortAudio devices that go through the sound server (PipeWire), so
        the mic chosen on the robot is used, even one plugged in later."""
        return [i for want in ("pulse", "default")
                for i, d in enumerate(sd.query_devices())
                if d["name"] == want and d["max_input_channels"] > 0]

    def _try_open(self, device, rate, callback):
        try:
            stream = sd.InputStream(device=device, samplerate=rate, channels=1,
                                    dtype="float32", blocksize=1024,
                                    callback=callback)
        except Exception as e:
            self._last_err = e
            return None
        self.sr = rate
        return stream

    def _open_input_stream(self, callback):
        """Open the mic. PortAudio reads its device list only once, so if the
        sound server can't be opened, refresh the list and try again; only
        then fall back to PortAudio's default device (at its own rate if
        needed)."""
        self._last_err = None
        for attempt in range(2):
            if attempt:
                print("🔄 Microphone not available, rescanning audio devices...")
                sd._terminate()
                sd._initialize()
            for dev in self._server_devices():
                stream = self._try_open(dev, self.target_sr, callback)
                if stream:
                    return stream
        try:
            native = int(sd.query_devices(kind="input")["default_samplerate"])
        except Exception as e:   # no mic at all
            raise RuntimeError(f"No microphone found: {e}") from e
        for rate in (self.target_sr, native):
            stream = self._try_open(None, rate, callback)
            if stream:
                print(f"⚠️ Using fallback microphone at {rate} Hz")
                return stream
        raise self._last_err

    # ----------------------------------------------------
    def listen_and_transcribe(self, silence_sec=1.5, threshold=0.02):
        """Listen with live energy bar, then transcribe via Google SR."""
        print("🎤 Listening... (waiting for speech)")

        chunks         = []
        silence_chunks = 0
        speech_started = False
        max_silence    = 0   # set below, once the stream's sample rate is known

        def callback(indata, frames, time, status):
            nonlocal silence_chunks, speech_started
            chunks.append(indata.copy())
            energy = float(np.sqrt(np.mean(indata ** 2)))

            if energy > threshold:
                speech_started = True
                silence_chunks = 0
                bars   = min(int(energy * 60), 30)
                filled = '█' * bars
                empty  = '░' * (30 - bars)
                print(f"   🎤 [{filled}{empty}] {energy:.4f}   ", end="\r")
            elif speech_started:
                silence_chunks += 1
                remaining_chunks = max_silence - silence_chunks
                if remaining_chunks > 0:
                    secs = remaining_chunks * 1024 / self.sr
                    print(f"   ⏸️  Silence — stopping in {secs:.1f}s              ", end="\r")

        stream      = self._open_input_stream(callback)
        max_silence = int(silence_sec * self.sr / 1024)
        max_chunks  = int(45 * self.sr / 1024)   # 45s safety cap

        with stream:
            while (
                (not speech_started or silence_chunks < max_silence)
                and len(chunks) < max_chunks
            ):
                sd.sleep(100)

        print()  # newline after bar

        if not speech_started:
            print("⚠️ No speech detected")
            return ""

        # ── Convert raw float32 → WAV bytes for SpeechRecognition ──
        audio_np  = np.concatenate(chunks).flatten()

        if np.max(np.abs(audio_np)) < 0.001:
            print("⚠️ Audio too quiet")
            return ""

        audio_i16 = (audio_np * 32767).astype(np.int16)
        buf = io.BytesIO()
        wav_write(buf, self.sr, audio_i16)
        buf.seek(0)

        audio_data = sr.AudioData(buf.read(), self.sr, 2)  # 2 bytes = int16

        # ── Transcribe ──
        print("🤖 Transcribing...")
        try:
            text = self.recognizer.recognize_google(
                audio_data,
                language=self.language
            ).strip()

            if text:
                print(f"📝 {text}")
            else:
                print("⚠️ Empty transcription")
            return text

        except sr.UnknownValueError:
            print("⚠️ Could not understand audio")
            return ""
        except sr.RequestError as e:
            print(f"❌ Speech Recognition error: {e}")
            return ""
