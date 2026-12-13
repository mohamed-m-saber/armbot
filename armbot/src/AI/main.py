"""
AI Robot Control System - Main Application
Supports BOTH VOICE and TEXT input with VOICE OUTPUT
Press 'v' for voice, or type normally for text
"""

import cv2
import json
import time
import os
import sys
from openai import OpenAI
from api_key import get_openrouter_key  # key lives in robot-config, not in code

from vision_utils import (
    load_calibration, undistort_image, find_workspace,
    detect_qr_codes, detect_colored_cubes
)
from ai_controller import AIRobotActionGenerator
from voice_input import VoiceInput
from voice_output import VoiceOutput  # NEW: Import voice output


# Configuration
os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = "hide"


# Add near the top with other constants, after BASE_DIR
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CALIBRATION_FILE = os.path.join(BASE_DIR, 'camera_calibration_data.npz')

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=get_openrouter_key(),
    default_headers={
        "HTTP-Referer": "http://localhost:3000",
        "X-Title": "robox Robot AI"
    }
)


def save_objects(objects, filename='workspace_objects.json'):
    """Save detected objects to JSON file"""
    with open(filename, 'w') as f:
        json.dump({
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
            'total_objects': len(objects),
            'objects': objects
        }, f, indent=4)
    return filename


def capture_workspace(cap, cam_mtx, dist, action_generator):
    """Capture and process current workspace frame"""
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


def display_camera_feed(cap, cam_mtx, dist, mode_text="", current_dets=None):
    """Display live camera feed with QR-client-style annotations."""
    ret, frame = cap.read()
    if not ret:
        return False

    undist, _, _ = undistort_image(frame, cam_mtx, dist)
    display = undist.copy()

    workspace = find_workspace(undist)

    if workspace:
        x, y, w, h, px_per_mm = workspace
        roi = undist[y:y + h, x:x + w]

        # ── Warped-ROI thumbnail (top-left corner) ────────────────────────────
        thumb = cv2.resize(roi, (320, 270))
        display[0:270, 0:320] = thumb
        cv2.rectangle(display, (0, 0), (320, 270), (0, 255, 255), 1)
        cv2.putText(display, "Warped ROI", (5, 15),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)

        # ── Detected objects panel ────────────────────────────────────────────
        if current_dets:
            for i, obj in enumerate(current_dets):
                label = obj.get('label', '?')
                x_mm  = obj.get('x_mm', 0)
                y_mm  = obj.get('y_mm', 0)
                line  = f"{label}: ({x_mm:.1f}, {y_mm:.1f}) mm"
                cv2.putText(display, line, (10, 290 + i * 28),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 0, 255), 2)
        else:
            cv2.putText(display, "No objects detected", (10, 290),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 100, 255), 2)

        # ── Mode / status text ────────────────────────────────────────────────
        if mode_text:
            cv2.putText(display, mode_text, (10, 50),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        else:
            cv2.putText(display, "READY - Press 'v' for voice or type command",
                        (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 220, 0), 2)

    else:
        cv2.putText(display, "Workspace not found", (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)

    cv2.imshow('Live View', display)
    return True


def process_ai_response(ai_response, action_generator, voice_output):
    """Process and display AI response with voice output"""
    action_type = ai_response.get('action_type')
    
    if action_type == 'EXECUTE':
        # Single action
        robot_action = ai_response.get('robot_action')
        explanation = robot_action.get('explanation')
        
        print(f"\n✅ ACTION GENERATED!")
        print(f"   {explanation}")
        print(f"   Pick: {robot_action['source_object']} at ({robot_action['source_position']['x_mm']}, {robot_action['source_position']['y_mm']})")
        print(f"   Place: {robot_action['target_object']} ({robot_action['target_type']})")
        
        # SPEAK the explanation
        voice_output.speak(f"Action generated. {explanation}")
        
        file = action_generator.save_action_to_file(robot_action)
        print(f"\n✅ Saved to: {file}")
    
    elif action_type == 'EXECUTE_MULTIPLE':
        # Multiple actions
        robot_actions = ai_response.get('robot_actions', [])
        total = ai_response.get('total_actions', len(robot_actions))
        overall_explanation = ai_response.get('overall_explanation', 'Multiple actions')
        
        print(f"\n✅ MULTIPLE ACTIONS GENERATED! ({total} actions)")
        print(f"   {overall_explanation}\n")
        
        # SPEAK the overall explanation
        voice_output.speak(f"Generated {total} actions. {overall_explanation}")
        
        for i, action in enumerate(robot_actions, 1):
            print(f"   Action {i}/{total}:")
            print(f"   • {action.get('explanation')}")
            print(f"     Pick: {action['source_object']} at ({action['source_position']['x_mm']}, {action['source_position']['y_mm']})")
            
            if action['target_type'] == 'BIN':
                print(f"     Place in: {action['target_object']}")
            elif action['target_type'] == 'CUBE':
                print(f"     Stack on: {action['target_object']} at ({action['target_position']['x_mm']}, {action['target_position']['y_mm']})")
            elif action['target_type'] == 'POSITION':
                print(f"     Place at: ({action['target_position']['x_mm']}, {action['target_position']['y_mm']})")
            print()
        
        file = action_generator.save_action_to_file(robot_actions)
        print(f"✅ All {total} actions saved to: {file}")
        
    elif action_type == 'CLARIFICATION_NEEDED':
        question = ai_response.get('question')
        print(f"\n❓ {question}")
        
        # SPEAK the question
        voice_output.speak(question)
        
        if 'available_options' in ai_response:
            options_text = "Options: " + ", ".join(ai_response['available_options'])
            print(f"   Options:")
            for opt in ai_response['available_options']:
                print(f"   • {opt}")
            voice_output.speak(options_text)
    
    elif action_type == 'DESCRIPTION':
        description = ai_response.get('description')
        print(f"\n💡 {description}")
        
        # SPEAK the description
        voice_output.speak(description)
    
    elif action_type == 'ERROR':
        error_msg = ai_response.get('error_message')
        print(f"\n❌ {error_msg}")
        
        # SPEAK the error
        voice_output.speak(f"Error: {error_msg}")


def check_input():
    """Check if user input is available (cross-platform)"""
    if sys.platform == 'win32':
        import msvcrt
        return msvcrt.kbhit()
    else:
        import select
        return select.select([sys.stdin], [], [], 0)[0]


def main():
    """Main application loop with voice input and output"""
    print("🤖 ENHANCED AI ROBOT CONTROL SYSTEM (Voice + Text + TTS)\n")
    print("Features:")
    print("  ✓ VOICE INPUT - Press 'v' in camera window")
    print("  ✓ TEXT INPUT - Type commands in terminal")
    print("  ✓ VOICE OUTPUT - AI speaks responses! 🔊")
    print("  ✓ Answers ALL questions about the workspace")
    print("  ✓ Understands coordinate system (200mm × 170mm)")
    print("  ✓ Vision-based object recognition")
    print("  ✓ Smart duplicate handling")
    print("  ✓ Conditional command execution\n")
    
    # Initialize camera
    cam_mtx, dist = load_calibration(CALIBRATION_FILE)
    cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 2560)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1440)
    cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    # Add these debug lines:
    actual_w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
    actual_h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
    actual_fps = cap.get(cv2.CAP_PROP_FPS)
    print(f"Camera actual resolution: {actual_w} x {actual_h} @ {actual_fps}fps")
    if not cap.isOpened():
        print("❌ Camera error")
        return
    
    print("✓ Vision AI ready\n")
    
    # Initialize AI controller
    action_generator = AIRobotActionGenerator(client)
    
    # Initialize voice input
    print("🎤 Initializing voice input...")
    try:
        voice_input = VoiceInput()
        voice_enabled = True
        print("✓ Voice input ready\n")
    except Exception as e:
        print(f"⚠️ Voice input failed to initialize: {e}")
        print("   Voice input will be disabled. Text input still available.\n")
        voice_enabled = False
    
    # Initialize voice output (TTS)
    print("🔊 Initializing text-to-speech...")
    try:
        voice_output = VoiceOutput(rate="-5%", volume="+0%")
        voice_output.speak("Voice output initialized. I can now speak my responses!")
        print("✓ Text-to-speech ready\n")
    except Exception as e:
        print(f"⚠️ TTS failed to initialize: {e}")
        print("   Voice output will be disabled.\n")
        voice_output = None
    
    print("💬 COMMAND MODE (camera running continuously)\n")
    print("Examples:")
    print("  SINGLE ACTIONS:")
    print("    • 'what do you see in the image'")
    print("    • 'where is the blue cube'")
    print("    • 'pick the red cube and place in blue bin'")
    print("  MULTIPLE ACTIONS:")
    print("    • 'do color sorting'")
    print("    • 'pick red and blue and place them in bina bin'")
    print("    • 'move all cubes to their bins'\n")
    
    print("Input Methods:")
    print("  🎤 VOICE: Press 'v' in the camera window, then speak")
    print("  ⌨️  TEXT: Type your command and press Enter")
    print("  Commands: 'quit' to exit | 'clear' to reset\n")
    
    cv2.namedWindow('Live View', cv2.WINDOW_NORMAL)
    print("📹 Starting camera feed...\n")
    print("💬 You: ", end='', flush=True)
    
    mode_text = ""
    
    # Main loop
    while True:
        # Display camera feed with mode indicator
        if not display_camera_feed(cap, cam_mtx, dist, mode_text):
            break
        
        mode_text = ""  # Clear mode text after displaying
        
        # Check for camera window key press
        key = cv2.waitKey(1) & 0xFF
        
        # Handle quit
        if key == ord('q'):
            print("\n👋 Exiting via camera window...")
            break
        
        # Handle voice input trigger
        if key == ord('v') and voice_enabled:
            print("\n🎤 VOICE MODE ACTIVATED")
            if voice_output:
                voice_output.speak("Listening")
            
            mode_text = "🎤 LISTENING..."
            
            # Display listening indicator
            display_camera_feed(cap, cam_mtx, dist, mode_text)
            cv2.waitKey(1)
            
            # Listen and transcribe
            user_input = voice_input.listen_and_transcribe()
            
            if not user_input or not user_input.strip():
                warning = "No voice input detected. Try again or type your command."
                print(f"⚠️ {warning}\n")
                if voice_output:
                    voice_output.speak(warning)
                print("💬 You: ", end='', flush=True)
                continue
            
            print(f"\n🎤 Voice command: \"{user_input}\"\n")
            
            # Process the voice command
            process_command(user_input, cap, cam_mtx, dist, action_generator, voice_output)
            print("\n💬 You: ", end='', flush=True)
            continue
        
        # Check for text input
        if not check_input():
            continue
        
        user_input = input()
        if not user_input.strip():
            print("💬 You: ", end='', flush=True)
            continue
        
        # Process text command
        process_command(user_input, cap, cam_mtx, dist, action_generator, voice_output)
        print("\n💬 You: ", end='', flush=True)
    
    # Cleanup
    cap.release()
    cv2.destroyAllWindows()
    if voice_output:
        voice_output.speak("Goodbye!")
    print("\n👋 Goodbye!")


def process_command(user_input, cap, cam_mtx, dist, action_generator, voice_output):
    """Process a command (from voice or text)"""
    u = user_input.lower().strip()
    
    # Handle special commands
    if any(w in u for w in ['quit', 'exit']):
        print("\n👋 Exiting...")
        if voice_output:
            voice_output.speak("Exiting. Goodbye!")
        cap.release()
        cv2.destroyAllWindows()
        sys.exit(0)
    
    if u == 'clear':
        action_generator.clear_history()
        msg = "Conversation history cleared"
        print(f"✅ {msg}")
        if voice_output:
            voice_output.speak(msg)
        return
    
    # Capture workspace
    print("📸 Capturing current workspace...")
    current_roi, current_dets, _ = capture_workspace(cap, cam_mtx, dist, action_generator)
    
    if current_roi is None:
        error_msg = "Workspace not found. Please ensure camera can see the workspace."
        print(f"❌ {error_msg}")
        if voice_output:
            voice_output.speak(error_msg)
        return
    
    print(f"✅ Detected {len(current_dets)} objects:")
    for o in current_dets:
        print(f"   • {o['label']} at ({o['x_mm']:.1f}mm, {o['y_mm']:.1f}mm)")
    
    # Generate AI response
    print("\n🤖 AI processing command...")
    if voice_output:
        voice_output.speak("Processing")
    
    ai_response = action_generator.generate_action_with_ai(user_input, current_roi)
    
    # Process and display response (with voice output)
    process_ai_response(ai_response, action_generator, voice_output)


if __name__ == "__main__":
    main()
