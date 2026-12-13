import cv2
import numpy as np
import os
import sys

# Add your package path if running outside ROS2
sys.path.insert(0, '/home/armbot/your_ws/src/color_pose_publisher/color_pose_publisher')

from calibration_utils import load_calibration, undistort_image
from vision_utils import find_workspace
from color_detection import detect_single_closest_cube

# ── Configuration ──────────────────────────────────────────────────────────────
CALIBRATION_FILE = "/home/armbot/armbot/src/color_pose_publisher/color_pose_publisher/assets/camera_calibration_data.npz"
REAL_WIDTH_MM    = 200
REAL_HEIGHT_MM   = 170
COLOR_PRIORITIES = {'Red': 1, 'Blue': 2, 'Green': 3}
# ───────────────────────────────────────────────────────────────────────────────

# Load calibration
camera_matrix, dist_coeffs = load_calibration(CALIBRATION_FILE)
print("✅ Calibration loaded.")

# Open camera
cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
cap.set(cv2.CAP_PROP_FRAME_WIDTH,  2560)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1440)

if not cap.isOpened():
    print("❌ Could not open camera.")
    exit(1)

actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
print(f"📷 Camera: {actual_w}×{actual_h}")

WIN = "Detection Feed — Q to quit"
cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
cv2.resizeWindow(WIN, 1280, 720)

print("──────────────────────────────────────────────")
print("  D  →  toggle debug mode (workspace overlay)")
print("  Q  →  quit")
print("──────────────────────────────────────────────")

debug = True
while True:
    ret, frame = cap.read()
    if not ret:
        print("❌ Failed to read frame.")
        break

    undistorted, new_cam_mtx, roi = undistort_image(frame, camera_matrix, dist_coeffs)

    # Always start with a display copy of the full undistorted frame
    display = undistorted.copy()

    workspace_data = find_workspace(
        undistorted,
        debug=debug,
        real_width_mm=200,
        real_height_mm=170
    )

    if workspace_data:
        wx, wy, ww, wh, px_per_mm = workspace_data

        # Run cube detection on the warped (perspective-corrected) image
        workspace_roi = undistorted[wy:wy+wh, wx:wx+ww]
        roi_display = workspace_roi.copy()

        result = detect_single_closest_cube(roi_display,px_per_mm,0,0,COLOR_PRIORITIES)

        # Paste warped feed in top-left corner as thumbnail
        thumb = cv2.resize(roi_display, (320, 270))
        display[0:270, 0:320] = thumb
        cv2.rectangle(display, (0, 0), (320, 270), (0, 255, 255), 1)
        cv2.putText(display, "Warped ROI", (5, 15),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)

        if result:
            x_mm, y_mm, theta_deg, color = result

            # Info panel below the thumbnail
            label_lines = [
                f"Color : {color}",
                f"X     : {x_mm:.1f} mm",
                f"Y     : {y_mm:.1f} mm",
                f"Theta : {theta_deg:.1f} deg",
            ]
            for i, line in enumerate(label_lines):
                cv2.putText(display, line, (10, 290 + i * 28),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 0, 255), 2)
        else:
            cv2.putText(display, "No cube detected", (10, 290),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 100, 255), 2)

    else:
        cv2.putText(display, "Workspace not found", (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)

    cv2.putText(display, f"Debug: {'ON' if debug else 'OFF'}  |  D=toggle  Q=quit",
                (20, display.shape[0] - 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)

    small = cv2.resize(display, (1280, 720))
    cv2.imshow(WIN, small)

    key = cv2.waitKey(1) & 0xFF
    if key == ord('q'):
        break
    elif key == ord('d'):
        debug = not debug
        print(f"🔍 Debug mode: {'ON' if debug else 'OFF'}")

cap.release()
cv2.destroyAllWindows()
