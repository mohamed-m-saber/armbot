import cv2
import numpy as np
from pyzbar.pyzbar import decode
from color_pose_publisher.pose_estimation import estimate_pose


CONTENT_PRIORITY = {'bina': 1, 'binb': 2, 'red': 3, 'green': 4, 'blue': 5}

# Distinct colour per QR label  (BGR)
LABEL_COLORS = {
    'bina':  (255, 200,   0),   # cyan-yellow
    'binb':  (255, 100, 100),   # light blue
    'red':   (  0,   0, 255),   # red
    'green': (  0, 200,   0),   # green
    'blue':  (255,   0,   0),   # blue
}
DEFAULT_COLOR    = (180, 180, 180)
SELECTED_COLOR   = (  0, 255, 255)   # bright cyan — marks the chosen cube


def detect_single_closest_qr(roi_frame, pixel_size_mm, offset_x=0, offset_y=0):
    """
    Detect QR-coded cubes in *roi_frame*, pick the highest-priority one,
    draw annotations directly onto roi_frame, and return its pose.

    Annotations drawn:
      • All valid QR codes  → coloured polygon outline + label
      • Selected QR code    → thick cyan outline + filled centre dot
                              + text panel (label, X, Y, θ)

    Returns:
        (x_mm, y_mm, theta_z, qr_data)  or  None if nothing found.
    """
    decoded_objects = decode(roi_frame)
    if not decoded_objects:
        return None

    candidates = []

    for obj in decoded_objects:
        qr_data = obj.data.decode('utf-8').strip().lower()
        if qr_data not in CONTENT_PRIORITY:
            continue

        pts = np.array([(p.x, p.y) for p in obj.polygon], dtype=np.int32)
        if len(pts) < 4:
            continue

        pose = estimate_pose(pts, pixel_size_mm, offset_x, offset_y)
        if pose[0] is None:
            continue

        x_mm, y_mm, _, _, _, theta_z = pose
        score = (CONTENT_PRIORITY[qr_data], y_mm)
        candidates.append((score, x_mm, y_mm, theta_z, qr_data, pts))

    if not candidates:
        return None

    # ── Draw all candidates (non-selected) first ─────────────────────────────
    candidates.sort(key=lambda c: c[0])
    best = candidates[0]

    for cand in candidates[1:]:
        _, cx, cy, ctheta, cdata, cpts = cand
        color = LABEL_COLORS.get(cdata, DEFAULT_COLOR)
        cv2.polylines(roi_frame, [cpts], True, color, 1)
        cx_px = int(np.mean(cpts[:, 0]))
        cy_px = int(np.mean(cpts[:, 1]))
        cv2.putText(roi_frame, cdata, (cx_px - 20, cy_px - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

    # ── Draw selected candidate with rich annotation ──────────────────────────
    _, x_mm, y_mm, theta_z, qr_data, pts = best

    # Thick cyan outline
    cv2.polylines(roi_frame, [pts], True, SELECTED_COLOR, 3)

    # Centre dot
    cx_px = int(np.mean(pts[:, 0]))
    cy_px = int(np.mean(pts[:, 1]))
    cv2.circle(roi_frame, (cx_px, cy_px), 5, SELECTED_COLOR, -1)

    # Arrow showing theta direction
    angle_rad = np.deg2rad(theta_z)
    arrow_len = 30
    tip = (int(cx_px + arrow_len * np.cos(angle_rad)),
           int(cy_px - arrow_len * np.sin(angle_rad)))
    cv2.arrowedLine(roi_frame, (cx_px, cy_px), tip, SELECTED_COLOR, 2,
                    tipLength=0.3)

    # Info text panel next to the selected cube
    panel_x = cx_px + 15
    panel_y = cy_px - 10
    info_lines = [
        f"{qr_data.upper()}",
        f"X:{x_mm:.1f}mm",
        f"Y:{y_mm:.1f}mm",
        f"th:{theta_z:.1f}d",
    ]
    for i, line in enumerate(info_lines):
        cv2.putText(roi_frame, line,
                    (panel_x, panel_y + i * 18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    SELECTED_COLOR, 1, cv2.LINE_AA)

    return x_mm, y_mm, theta_z, qr_data
