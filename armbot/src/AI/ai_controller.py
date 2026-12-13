"""
AI Robot Action Generator - Handles AI communication and action generation
"""

from api_key import get_ai_model  # model name lives in robot-config, see api_key.py
import json
import time
import re
import os
import base64
import cv2
from prompts import get_system_prompt


BASE_DIR           = "/home/armbot/armbot/src/AI"
ROBOT_ACTIONS_FILE = os.path.join(BASE_DIR, "robot_actions.json")
OBJECTS_FILE       = os.path.join(BASE_DIR, "workspace_objects.json")


class AIRobotActionGenerator:
    """AI-powered robot action generator with vision and conversation capabilities"""

    def __init__(self, client, rate_limit_seconds=2):
        self.client              = client
        self.objects_data        = {}
        self.conversation_history = []
        self.AVAILABLE_BINS      = ['Red_Bin', 'Blue_Bin', 'Green_Bin', 'BINA_Bin', 'BINB_Bin']
        self.last_api_call_time  = 0
        self.rate_limit_seconds  = rate_limit_seconds

    def load_objects(self, json_file=OBJECTS_FILE):
        """Load detected objects from JSON file"""
        try:
            with open(json_file, 'r') as f:
                self.objects_data = json.load(f)
            return True
        except Exception:
            return False

    def _wait_for_rate_limit(self):
        """Enforce rate limiting between API calls"""
        elapsed = time.time() - self.last_api_call_time
        if elapsed < self.rate_limit_seconds:
            time.sleep(self.rate_limit_seconds - elapsed)
        self.last_api_call_time = time.time()

    def _frame_to_base64(self, frame):
        """Convert CV2 frame to base64 string"""
        _, buffer = cv2.imencode('.jpg', frame)
        return base64.b64encode(buffer).decode('utf-8')

    def _build_workspace_description(self):
        """Build formatted workspace state description"""
        objs = self.objects_data.get('objects', [])

        objects_list = "\n".join(
            f"  - {o['label']} ({o['type']}) at position "
            f"x={o['x_mm']}mm, y={o['y_mm']}mm, angle={o['theta_z']}°"
            for o in objs
        ) if objs else ""

        label_counts = {}
        for o in objs:
            label_counts[o['label']] = label_counts.get(o['label'], 0) + 1

        duplicates_info = "\n".join(
            f"  - {label}: {count} instances"
            for label, count in label_counts.items() if count > 1
        ) or "  - No duplicates"

        return objects_list, duplicates_info

    def _format_history(self):
        """Format conversation history for context"""
        if not self.conversation_history:
            return "No previous conversation."

        formatted = []
        for entry in self.conversation_history[-3:]:   # last 3 exchanges
            formatted.append(f"User: {entry['user']}")
            ai_data = entry['ai']

            if ai_data.get('action_type') == 'DESCRIPTION':
                formatted.append(f"AI: [DESCRIPTION] {ai_data.get('description', '')[:100]}...")
            elif ai_data.get('action_type') == 'CLARIFICATION_NEEDED':
                formatted.append(f"AI: [ASKED] {ai_data.get('question', '')}")
            elif ai_data.get('action_type') == 'EXECUTE':
                action = ai_data.get('robot_action', {})
                formatted.append(f"AI: [EXECUTED] {action.get('explanation', '')}")
            else:
                formatted.append(f"AI: {json.dumps(ai_data)[:100]}...")

        return "\n".join(formatted)

    def _clean_json_response(self, text):
        """Clean and extract JSON from AI response"""
        text = re.sub(r'```(?:json)?', '', text).strip()
        json_match = re.search(r'\{.*\}', text, re.DOTALL)
        return json_match.group(0) if json_match else text

    def generate_action_with_ai(self, user_command, frame=None):
        """Generate AI response for user command with optional vision"""
        objects_list, duplicates_info = self._build_workspace_description()

        prompt = get_system_prompt(
            objects_list=objects_list,
            duplicates_info=duplicates_info,
            available_bins=self.AVAILABLE_BINS,
            conversation_history=self._format_history(),
            user_command=user_command
        )

        try:
            self._wait_for_rate_limit()

            messages_payload = [{
                "role": "user",
                "content": [{"type": "text", "text": prompt}]
            }]

            if frame is not None:
                base64_image = self._frame_to_base64(frame)
                messages_payload[0]["content"].append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}
                })

            response = self.client.chat.completions.create(
                model=get_ai_model(),
                messages=messages_payload
            )

            text         = response.choices[0].message.content.strip()
            cleaned_text = self._clean_json_response(text)

            print(f"\n   🤖 AI Response Preview: {cleaned_text[:200]}...")

            ai_response = json.loads(cleaned_text)

            self.conversation_history.append({
                "user": user_command,
                "ai":   ai_response
            })

            return ai_response

        except json.JSONDecodeError as e:
            print(f"   ❌ JSON parsing failed: {e}")
            print(f"   Raw response: {text[:500] if 'text' in locals() else 'No response'}")
            return {
                "action_type":   "ERROR",
                "error_message": "AI response parsing failed. Please try again."
            }
        except Exception as e:
            print(f"   ❌ AI request failed: {e}")
            return {
                "action_type":   "ERROR",
                "error_message": f"AI processing error: {str(e)}"
            }

    def save_action_to_file(self, robot_action_data, filename=ROBOT_ACTIONS_FILE):
        """Save executable robot action(s) to JSON file at fixed absolute path."""

        if isinstance(robot_action_data, dict):
            robot_action_data.setdefault('success', True)
            robot_action_data.setdefault('error', None)
            actions = [robot_action_data]
            total   = 1
        elif isinstance(robot_action_data, list):
            for action in robot_action_data:
                action.setdefault('success', True)
                action.setdefault('error', None)
            actions = robot_action_data
            total   = len(robot_action_data)
        else:
            raise ValueError("robot_action_data must be dict or list")

        output = {
            'timestamp':    time.strftime('%Y-%m-%d %H:%M:%S'),
            'total_actions': total,
            'actions':       actions
        }

        with open(filename, 'w') as f:
            json.dump(output, f, indent=4)

        return filename

    def clear_history(self):
        """Clear conversation history"""
        self.conversation_history = []
