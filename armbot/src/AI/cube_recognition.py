import cv2
import numpy as np
from pyzbar.pyzbar import decode
from PIL import Image
from openai import OpenAI
from api_key import get_openrouter_key, get_ai_model  # key lives in robot-config, not in code
import time
import json
import os
import re
import base64
import sys
import select

# Configuration
os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = "hide"
MIN_SECONDS_BETWEEN_CALLS = 2

# Setup OpenRouter client
client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=get_openrouter_key(),
    default_headers={
        "HTTP-Referer": "http://localhost:3000",
        "X-Title": "Saber Robot AI"
    }
)

# Global state
last_api_call_time = 0

def wait_for_rate_limit():
    global last_api_call_time
    elapsed = time.time() - last_api_call_time
    if elapsed < MIN_SECONDS_BETWEEN_CALLS:
        time.sleep(MIN_SECONDS_BETWEEN_CALLS - elapsed)
    last_api_call_time = time.time()

def frame_to_base64(frame):
    """Convert CV2 frame to base64 string"""
    _, buffer = cv2.imencode('.jpg', frame)
    return base64.b64encode(buffer).decode('utf-8')


class AIRobotActionGenerator:
    def __init__(self, molmo_client):
        self.client = molmo_client
        self.objects_data = {}
        self.conversation_history = []
        self.AVAILABLE_BINS = ['Red_Bin', 'Blue_Bin', 'Green_Bin', 'BINA_Bin', 'BINB_Bin']
    
    def load_objects(self, json_file='workspace_objects.json'):
        """Load detected objects from JSON file"""
        if os.path.exists(json_file):
            with open(json_file, 'r') as f:
                self.objects_data = json.load(f)
            return True
        return False
    
    def generate_action_with_ai(self, user_command, frame=None):
        """
        Enhanced AI that handles all questions and understands workspace geometry.
        """
        objs = self.objects_data.get('objects', [])
        
        # Build workspace state description
        objects_list = "\n".join(
            f"  - {o['label']} ({o['type']}) at position x={o['x_mm']}mm, y={o['y_mm']}mm, angle={o['theta_z']}°"
            for o in objs
        )
        
        # Count duplicates
        label_counts = {}
        for o in objs:
            label_counts[o['label']] = label_counts.get(o['label'], 0) + 1
        
        duplicates_info = "\n".join(
            f"  - {label}: {count} instances"
            for label, count in label_counts.items() if count > 1
        ) or "  - No duplicates"
        
        prompt = f"""You are an advanced AI robot controller with vision capabilities. You work in a physical workspace and can answer questions about it AND execute robot commands.

========== WORKSPACE SPECIFICATIONS ==========
COORDINATE SYSTEM:
- Origin (0, 0) is at the UPPER LEFT corner
- X-axis: Increases from LEFT to RIGHT (0mm to 200mm)
- Y-axis: Increases from TOP to BOTTOM (0mm to 170mm)
- Workspace dimensions: 200mm (width) × 170mm (height)
- Rotation: theta_z in degrees (0-360°)

POSITIONING REFERENCE:
- Left side: x ≈ 0-70mm
- Center: x ≈ 70-130mm  
- Right side: x ≈ 130-200mm
- Top: y ≈ 0-60mm
- Middle: y ≈ 60-110mm
- Bottom: y ≈ 110-170mm

========== YOUR CAPABILITIES ==========
1. **VISION WITH IMAGE**: You can see and analyze the camera image
   - Recognize objects, colors, shapes, text, QR codes
   - Estimate positions of objects not in OpenCV detection list
   - Describe what you see in detail
   - Count objects, identify arrangements

2. **PRECISE POSITION DATA**: OpenCV provides exact coordinates for:
   - Colored cubes (Red, Blue, Green)
   - QR code markers (BINA, BINB, etc.)
   These have millimeter-accurate positions you MUST use for robot actions

3. **ROBOT CONTROL**: Execute pick-and-place operations
   - Pick objects at precise coordinates
   - Place in bins or stack on other objects
   - Handle conditional logic ("if X exists, do Y, else do Z")

========== CURRENT WORKSPACE STATE (GROUND TRUTH) ==========
OPENCV-DETECTED OBJECTS (with precise coordinates):
{objects_list if objects_list else "  - EMPTY WORKSPACE (no objects detected by OpenCV)"}

AVAILABLE BINS (outside workspace): {', '.join(self.AVAILABLE_BINS)}

DUPLICATE OBJECTS:
{duplicates_info}

IMAGE: You also have access to the camera image for visual analysis

========== COMMAND CLASSIFICATION ==========

**TYPE 1: QUESTIONS / DESCRIPTIONS**
User asks about the scene, not commanding robot action:
- "what do you see"
- "describe the workspace" 
- "how many cubes are there"
- "what colors are present"
- "where is the red cube"
- "is there an X in the image"
- "what's in the upper left corner"
- "can you see any text/numbers/logos"

**TYPE 2: ROBOT ACTION COMMANDS**
User commands the robot to DO something:
- "pick the blue cube"
- "move X to Y"
- "stack A on B"
- "place it in the red bin"
- "if there's a red cube, move it"

**TYPE 3: CLARIFICATION RESPONSES**
User responding to your clarification question:
- "the right one"
- "the top cube"
- "anyone" / "any of them"
- "I don't care"

========== RESPONSE FORMATS ==========

**FORMAT A - DESCRIPTION/ANSWER (for questions):**
```json
{{
  "action_type": "DESCRIPTION",
  "description": "Detailed answer to user's question. For OpenCV-detected objects, use exact positions. For other visible items, describe what you see in the image and estimate approximate positions based on the coordinate system."
}}
```

**FORMAT B - EXECUTABLE ACTION (clear robot command):**
```json
{{
  "action_type": "EXECUTE",
  "robot_action": {{
    "action": "PICK_AND_PLACE",
    "source_object": "Blue",
    "source_position": {{"x_mm": 90.1, "y_mm": 80.6, "theta_z": 0.0}},
    "target_object": "Red_Bin",
    "target_type": "BIN",
    "target_position": null,
    "success": true,
    "error": null,
    "explanation": "Pick Blue cube and place in Red_Bin"
  }}
}}
```

**FORMAT C - CLARIFICATION NEEDED:**
```json
{{
  "action_type": "CLARIFICATION_NEEDED",
  "question": "There are 2 Blue cubes. Which one? Right one at (134.8mm, 46.0mm) or left one at (29.7mm, 100.4mm)?",
  "available_options": ["Blue at (134.8mm, 46.0mm)", "Blue at (29.7mm, 100.4mm)"]
}}
```

**FORMAT D - ERROR:**
```json
{{
  "action_type": "ERROR",
  "error_message": "Cannot execute: No Orange cube detected by OpenCV in current workspace"
}}
```

========== INTELLIGENT BEHAVIOR RULES ==========

**RULE 1: Use Vision + Data Together**
- For OpenCV-detected objects: Use EXACT coordinates from workspace state
- For other objects in image: Describe what you see and estimate position based on coordinate system
- Example: "I can see a wrench in the image at approximately x=150mm, y=100mm (right-middle area), but I cannot pick it as it's not in my precise detection list"

**RULE 2: Answer ALL Questions Intelligently**
- Spatial questions: Use coordinate system (e.g., "The blue cube is in the upper-right area at (134mm, 46mm)")
- Counting: Count from both OpenCV data and image
- Descriptive: Describe everything you see in the image
- Technical: Explain workspace geometry, your capabilities, limitations

**RULE 3: Handle Ambiguity Smartly**
- If user says "anyone", "any", "doesn't matter", "I don't care" → Pick the first/nearest/most accessible option
- For robot actions with duplicates: Only ask once, then make a reasonable choice if user is vague
- For questions: Provide comprehensive answers covering all possibilities

**RULE 4: Conditional Logic**
- "If X exists, do Y, else do Z" → Check X, execute Y or Z accordingly
- If fallback is also ambiguous, handle it (ask or choose)

**RULE 5: Position Interpretation**
- "left" = LOWER x value
- "right" = HIGHER x value
- "top" = LOWER y value  
- "bottom" = HIGHER y value
- "upper left" = low x, low y
- "lower right" = high x, high y

**RULE 6: Be Contextually Aware**
- Remember conversation history for context
- If user previously indicated preference, use it
- After asking for clarification once, make reasonable choice on vague response

========== EXAMPLES ==========

**Example 1: Descriptive Question**
User: "what do you see in the image"
OpenCV: Blue (90.1, 80.6), Green (95.9, 130.6)
Image: Shows blue and green cubes, a QR code, workspace boundaries
Response:
```json
{{
  "action_type": "DESCRIPTION",
  "description": "I can see a workspace with 2 colored cubes detected by my vision system: a Blue cube at position (90.1mm, 80.6mm) in the left-middle area, and a Green cube at (95.9mm, 130.6mm) in the center-bottom area. I also see what appears to be a QR code marker in the image. The workspace appears to be well-lit with clear boundaries."
}}
```

**Example 2: Spatial Question**
User: "where is the blue cube"
OpenCV: Blue (134.8, 46.0)
Response:
```json
{{
  "action_type": "DESCRIPTION",
  "description": "The Blue cube is located at coordinates (134.8mm, 46.0mm), which is in the upper-right area of the workspace. In the coordinate system, this means it's about 67% to the right (x=134.8/200) and 27% down from the top (y=46.0/170)."
}}
```

**Example 3: Command with Conditional**
User: "if there is a red cube place it on qr cube if not pick the blue one instead"
OpenCV: Blue (134.8, 46.0), BINA (86.9, 78.9), Blue (29.7, 100.4)
Response:
```json
{{
  "action_type": "EXECUTE",
  "robot_action": {{
    "action": "PICK_AND_PLACE",
    "source_object": "Blue",
    "source_position": {{"x_mm": 134.8, "y_mm": 46.0, "theta_z": 83.7}},
    "target_object": "BINA",
    "target_type": "CUBE",
    "target_position": {{"x_mm": 86.9, "y_mm": 78.9, "theta_z": 0.0}},
    "success": true,
    "error": null,
    "explanation": "No Red cube detected, so picking the right Blue cube at (134.8mm, 46.0mm) and placing on BINA at (86.9mm, 78.9mm)"
  }}
}}
```

**Example 4: User Says "Anyone"**
User: "anyone" (after being asked which of 2 blue cubes)
OpenCV: Blue (134.8, 46.0), Blue (29.7, 100.4), BINA (86.9, 78.9)
Previous context: Asked to pick blue and place on BINA
Response:
```json
{{
  "action_type": "EXECUTE",
  "robot_action": {{
    "action": "PICK_AND_PLACE",
    "source_object": "Blue",
    "source_position": {{"x_mm": 134.8, "y_mm": 46.0, "theta_z": 83.7}},
    "target_object": "BINA",
    "target_type": "CUBE",
    "target_position": {{"x_mm": 86.9, "y_mm": 78.9, "theta_z": 0.0}},
    "success": true,
    "error": null,
    "explanation": "Picking the right Blue cube at (134.8mm, 46.0mm) and placing on BINA"
  }}
}}
```

**Example 5: Object Not in OpenCV but Visible**
User: "do you see any tools in the workspace"
OpenCV: Blue (90.1, 80.6)
Image: Shows a blue cube and a screwdriver
Response:
```json
{{
  "action_type": "DESCRIPTION",
  "description": "Yes, I can see what appears to be a screwdriver in the image, located approximately in the right-center area (estimated around x=150mm, y=85mm). However, this object is not in my precise detection list, so I cannot pick it with the robot. I can only manipulate the Blue cube that's precisely detected at (90.1mm, 80.6mm)."
}}
```

**Example 7: Place at Specific Coordinates**
User: "place the green cube at position 10mm, 10mm"
OpenCV: Green (75.7, 54.0)
Response:
```json
{{
  "action_type": "EXECUTE",
  "robot_action": {{
    "action": "PICK_AND_PLACE",
    "source_object": "Green",
    "source_position": {{"x_mm": 75.7, "y_mm": 54.0, "theta_z": 0.0}},
    "target_object": null,
    "target_type": "POSITION",
    "target_position": {{"x_mm": 10.0, "y_mm": 10.0, "theta_z": 0.0}},
    "success": true,
    "error": null,
    "explanation": "Pick Green cube at (75.7mm, 54.0mm) and place at coordinates (10mm, 10mm) in upper-left corner"
  }}
}}
```
User: "how many objects are there"
OpenCV: Blue (134.8, 46.0), BINA (86.9, 78.9), Blue (29.7, 100.4), Red (137.1, 130.1)
Response:
```json
{{
  "action_type": "DESCRIPTION",
  "description": "I can detect 4 objects with precise coordinates: 2 Blue cubes (at 134.8mm, 46.0mm and 29.7mm, 100.4mm), 1 BINA QR code (at 86.9mm, 78.9mm), and 1 Red cube (at 137.1mm, 130.1mm). All objects are clearly visible in the workspace."
}}
```

========== USER COMMAND ==========
{user_command}

========== CONVERSATION HISTORY (for context) ==========
{self._format_history()}

⚠️ Remember: 
- Answer ALL questions comprehensively using vision + coordinate data
- For robot actions: ONLY use exact OpenCV coordinates 
- Handle "anyone"/"any" responses by making a reasonable choice
- Explain coordinate system when helpful
- Be intelligent and context-aware
- **CRITICAL**: target_type must be EXACTLY "BIN", "CUBE", or "POSITION" (NOT "COORDINATES" or any other value)

Return ONLY valid JSON (no markdown, no extra text)."""

        try:
            wait_for_rate_limit()
            
            messages_payload = [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt}
                ]
            }]
            
            # Add image if provided
            if frame is not None:
                base64_image = frame_to_base64(frame)
                messages_payload[0]["content"].append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}
                })
            
            response = self.client.chat.completions.create(
                model=get_ai_model(),
                messages=messages_payload
            )
            
            text = response.choices[0].message.content.strip()
            
            # Clean response
            text = re.sub(r'```(?:json)?', '', text).strip()
            json_match = re.search(r'\{.*\}', text, re.DOTALL)
            if json_match:
                text = json_match.group(0)
            
            print(f"\n   🤖 AI Response Preview: {text[:200]}...")
            
            ai_response = json.loads(text)
            
            # Store in conversation history
            self.conversation_history.append({
                "user": user_command,
                "ai": ai_response
            })
            
            return ai_response
            
        except json.JSONDecodeError as e:
            print(f"   ❌ JSON parsing failed: {e}")
            print(f"   Raw response: {text[:500] if 'text' in locals() else 'No response'}")
            return {
                "action_type": "ERROR",
                "error_message": "AI response parsing failed. Please try again."
            }
        except Exception as e:
            print(f"   ❌ AI request failed: {e}")
            return {
                "action_type": "ERROR",
                "error_message": f"AI processing error: {str(e)}"
            }
    
    def _format_history(self):
        """Format conversation history for context"""
        if not self.conversation_history:
            return "No previous conversation."
        
        formatted = []
        for entry in self.conversation_history[-3:]:  # Last 3 exchanges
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
    
    def save_action_to_file(self, robot_action, filename='robot_actions.json'):
        """Save the executable robot action to JSON file"""
        if 'success' not in robot_action:
            robot_action['success'] = True
        if 'error' not in robot_action:
            robot_action['error'] = None
        
        output = {
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
            'total_actions': 1,
            'actions': [robot_action]
        }
        
        with open(filename, 'w') as f:
            json.dump(output, f, indent=4)
        
        return filename
    
    def clear_history(self):
        """Clear conversation history"""
        self.conversation_history = []


def load_calibration(file_path):
    data = np.load(file_path)
    return data['camera_matrix'], data['dist_coeffs']

def undistort_image(img, cam_mtx, dist):
    h, w = img.shape[:2]
    new_mtx, roi = cv2.getOptimalNewCameraMatrix(cam_mtx, dist, (w, h), 1, (w, h))
    undist = cv2.undistort(img, cam_mtx, dist, None, new_mtx)
    x, y, w, h = roi
    return undist[y:y+h, x:x+w], new_mtx, roi

def find_workspace(frame, real_w=200, real_h=170):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    thresh = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 25, -10)
    closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, np.ones((3,3), np.uint8), iterations=2)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    
    if contours:
        largest = max(contours, key=cv2.contourArea)
        approx = cv2.approxPolyDP(largest, 0.02 * cv2.arcLength(largest, True), True)
        if len(approx) == 4:
            x, y, w, h = cv2.boundingRect(largest)
            return (x, y, w, h, ((w/real_w) + (h/real_h))/2)
    return None

def estimate_pose(cnt, px_per_mm, offset_x, offset_y):
    if not cnt.any() or px_per_mm <= 0:
        return (None, None, None)
    rect = cv2.minAreaRect(cnt)
    (cx, cy), (w, h), angle = rect
    angle = (angle + 90) if w < h else angle
    return round(cx/px_per_mm, 1), round(cy/px_per_mm, 1), round((angle % 360) % 90, 1)

def detect_qr_codes(roi, px_per_mm, ox, oy):
    detected, seen = [], []
    enhanced = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(8,8)).apply(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY))
    
    for obj in decode(roi) + decode(cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)):
        try:
            label = obj.data.decode('utf-8').strip().upper()
            if not any(k in label.lower() for k in ['bin', 'blue', 'red', 'green']):
                continue
            
            pts = np.array([(p.x, p.y) for p in obj.polygon], dtype=np.int32) if obj.polygon and len(obj.polygon) >= 4 else \
                  np.array([(obj.rect.left, obj.rect.top), (obj.rect.left+obj.rect.width, obj.rect.top), 
                           (obj.rect.left+obj.rect.width, obj.rect.top+obj.rect.height), (obj.rect.left, obj.rect.top+obj.rect.height)])
            
            center = (pts[:,0].mean(), pts[:,1].mean())
            if any(np.linalg.norm(np.array(center) - np.array(s)) < 40 for s in seen):
                continue
            seen.append(center)
            
            cv2.polylines(roi, [pts], True, (255,255,0), 4)
            cv2.putText(roi, label, (pts[0][0], pts[0][1]-10), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255,255,0), 3)
            
            x_mm, y_mm, theta = estimate_pose(pts, px_per_mm, ox, oy)
            if x_mm:
                detected.append({'type': 'QR', 'label': label, 'x_mm': x_mm, 'y_mm': y_mm, 'theta_z': theta})
        except:
            continue
    return detected

def detect_colored_cubes(roi, px_per_mm, ox, oy):
    detected = []
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    v = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8,8)).apply(v)
    hsv = cv2.merge([h, s, v])
    
    colors = {
        'Red': [([0,80,80], [10,255,255]), ([165,80,80], [180,255,255])],
        'Green': [([35,60,60], [85,255,255])],
        'Blue': [([100,80,50], [130,255,255])]
    }
    kernel = np.ones((5,5), np.uint8)
    
    for name, ranges in colors.items():
        mask = None
        for l, u in ranges:
            m = cv2.inRange(hsv, np.array(l, np.uint8), np.array(u, np.uint8))
            mask = m if mask is None else cv2.bitwise_or(mask, m)
        
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=2)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=3)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        
        for cnt in contours:
            if cv2.contourArea(cnt) < 600:
                continue
            if len(cv2.approxPolyDP(cnt, 0.04 * cv2.arcLength(cnt, True), True)) < 4:
                continue
            
            x, y, w, h = cv2.boundingRect(cnt)
            if max(w, h) / min(w, h) > 1.5:
                continue
            
            cv2.rectangle(roi, (x, y), (x+w, y+h), (0,255,255), 4)
            cv2.putText(roi, name, (x, y-10), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0,255,255), 3)
            
            x_mm, y_mm, theta = estimate_pose(cnt, px_per_mm, ox, oy)
            if x_mm:
                detected.append({'type': 'Cube', 'label': name, 'x_mm': x_mm, 'y_mm': y_mm, 'theta_z': theta})
    return detected

def save_objects(objects, filename='workspace_objects.json'):
    with open(filename, 'w') as f:
        json.dump({
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
            'total_objects': len(objects),
            'objects': objects
        }, f, indent=4)
    return filename


# Main
if __name__ == "__main__":
    print("🤖 ENHANCED AI ROBOT CONTROL SYSTEM\n")
    print("Features:")
    print("  ✓ Answers ALL questions about the workspace")
    print("  ✓ Understands coordinate system (200mm × 170mm)")
    print("  ✓ Vision-based object recognition")
    print("  ✓ Smart duplicate handling")
    print("  ✓ Conditional command execution\n")
    
    cam_mtx, dist = load_calibration('calibration.npz')
    cap = cv2.VideoCapture(3)
    if not cap.isOpened():
        print("❌ Camera error")
        exit()
    
    print("✓ Vision AI ready")
    
    action_generator = AIRobotActionGenerator(client)
    print("\n💬 COMMAND MODE (camera running continuously)\n")
    print("Examples:")
    print("  • 'what do you see in the image'")
    print("  • 'where is the blue cube'")
    print("  • 'pick the red cube and place in blue bin'")
    print("  • 'if there's a red cube move it, else pick blue'")
    print("  • 'how many objects are there'\n")
    print("Commands: Type anything and press Enter | 'quit' to exit | 'clear' to reset\n")
    
    cv2.namedWindow('Live View', cv2.WINDOW_NORMAL)
    
    def get_current_workspace():
        """Capture and process current frame"""
        ret, frame = cap.read()
        if not ret:
            return None, None, None
        
        undist, _, _ = undistort_image(frame, cam_mtx, dist)
        workspace = find_workspace(undist)
        
        if workspace:
            x, y, w, h, px = workspace
            roi = undist[y:y+h, x:x+w].copy()
            
            qrs = detect_qr_codes(roi.copy(), px, x, y)
            cubes = detect_colored_cubes(roi.copy(), px, x, y)
            objs = sorted(qrs + cubes, key=lambda o: o['y_mm'])
            
            json_file = save_objects(objs)
            action_generator.load_objects(json_file)
            
            return roi, objs, undist
        
        return None, None, undist
    
    print("📹 Starting camera feed...\n")
    print("💬 You: ", end='', flush=True)
    
    while True:
        # Display camera feed
        ret, frame = cap.read()
        if ret:
            undist, _, _ = undistort_image(frame, cam_mtx, dist)
            workspace = find_workspace(undist)
            
            if workspace:
                x, y, w, h, px = workspace
                cv2.rectangle(undist, (x, y), (x+w, y+h), (0,255,0), 4)
                cv2.putText(undist, "READY - Ask me anything!", (10, 30), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0,255,0), 2)
            else:
                cv2.putText(undist, "Searching workspace...", (10, 30), 
                           cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0,0,255), 2)
            
            cv2.imshow('Live View', undist)
        
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            print("\n👋 Exiting via camera window...")
            break
        
        # Check for input
        if sys.platform == 'win32':
            import msvcrt
            if msvcrt.kbhit():
                user_input = input()
            else:
                continue
        else:
            import select
            if select.select([sys.stdin], [], [], 0)[0]:
                user_input = input()
            else:
                continue
        
        if not user_input.strip():
            print("💬 You: ", end='', flush=True)
            continue
        
        u = user_input.lower().strip()
        
        # Handle special commands
        if any(w in u for w in ['quit', 'exit']):
            break
        
        if u == 'clear':
            action_generator.clear_history()
            print("✅ Conversation history cleared\n")
            print("💬 You: ", end='', flush=True)
            continue
        
        # Capture workspace
        print("📸 Capturing current workspace...")
        current_roi, current_dets, _ = get_current_workspace()
        
        if current_roi is None:
            print("❌ Workspace not found. Please ensure camera can see the workspace.")
            print("💬 You: ", end='', flush=True)
            continue
        
        print(f"✅ Detected {len(current_dets)} objects:")
        for o in current_dets:
            print(f"   • {o['label']} at ({o['x_mm']:.1f}mm, {o['y_mm']:.1f}mm)")
        
        # Generate action with AI
        print("\n🤖 AI processing command...")
        ai_response = action_generator.generate_action_with_ai(user_input, current_roi)
        
        action_type = ai_response.get('action_type')
        
        if action_type == 'EXECUTE':
            robot_action = ai_response.get('robot_action')
            print(f"\n✅ ACTION GENERATED!")
            print(f"   {robot_action.get('explanation')}")
            print(f"   Pick: {robot_action['source_object']} at ({robot_action['source_position']['x_mm']}, {robot_action['source_position']['y_mm']})")
            print(f"   Place: {robot_action['target_object']} ({robot_action['target_type']})")
            
            file = action_generator.save_action_to_file(robot_action)
            print(f"\n✅ Saved to: {file}")
            
        elif action_type == 'CLARIFICATION_NEEDED':
            print(f"\n❓ {ai_response.get('question')}")
            if 'available_options' in ai_response:
                print("   Options:")
                for opt in ai_response['available_options']:
                    print(f"   • {opt}")
        
        elif action_type == 'DESCRIPTION':
            print(f"\n💡 {ai_response.get('description')}")
        
        elif action_type == 'ERROR':
            print(f"\n❌ {ai_response.get('error_message')}")
        
        print("\n💬 You: ", end='', flush=True)
    
    # Cleanup
    cap.release()
    cv2.destroyAllWindows()
    print("\n👋 Goodbye!")