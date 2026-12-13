"""
OpenRouter API key for the AI mode.

The key is NOT stored in the code or the Docker image. It is read from:
  1. the OPENROUTER_API_KEY environment variable, if set, or
  2. the file robot-config/openrouter_api_key next to run.sh on the robot
     (mounted into the container at /home/armbot/armbot/robot-config).

To set or change the key on the robot:
  nano ~/armbot_docker/robot-config/openrouter_api_key   # paste the key, save
  chmod 600 ~/armbot_docker/robot-config/openrouter_api_key
Then restart AI mode. No image rebuild is needed.

The AI model works the same way: OPENROUTER_MODEL, or the file
robot-config/openrouter_model (one line, e.g. google/gemini-3.8-flash).
If OpenRouter retires a model (error 404 "no longer available"), put a current
one from https://openrouter.ai/models in that file and restart AI mode.
"""
import os

KEY_FILE = os.environ.get(
    "OPENROUTER_API_KEY_FILE",
    "/home/armbot/armbot/robot-config/openrouter_api_key",
)


def get_openrouter_key():
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key and os.path.isfile(KEY_FILE):
        with open(KEY_FILE) as f:
            key = f.read().strip()
    if not key:
        raise RuntimeError(
            "No OpenRouter API key. Put your key in "
            "~/armbot_docker/robot-config/openrouter_api_key on the robot "
            "(get one at https://openrouter.ai/keys), then restart AI mode."
        )
    return key


DEFAULT_MODEL = "google/gemini-3.8-flash"
MODEL_FILE = os.environ.get(
    "OPENROUTER_MODEL_FILE",
    "/home/armbot/armbot/robot-config/openrouter_model",
)


def get_ai_model():
    model = os.environ.get("OPENROUTER_MODEL", "").strip()
    if not model and os.path.isfile(MODEL_FILE):
        with open(MODEL_FILE) as f:
            model = f.read().strip()
    return model or DEFAULT_MODEL
