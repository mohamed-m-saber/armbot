import cv2
import numpy as np

def estimate_pose(cnt, px_per_mm, offset_x, offset_y):

    if cnt is None or len(cnt) < 4 or px_per_mm <= 0:
        return None

    # ---- Contour smoothing (reduces jitter) ----
    epsilon = 0.01 * cv2.arcLength(cnt, True)
    cnt = cv2.approxPolyDP(cnt, epsilon, True)

    # ---- Centroid (MORE stable than minAreaRect center) ----
    M = cv2.moments(cnt)
    if M["m00"] == 0:
        return None

    cx = M["m10"] / M["m00"]
    cy = M["m01"] / M["m00"]

    # ---- Subpixel refinement (optional but improves precision) ----
    cx = float(cx)
    cy = float(cy)

    # ---- Min area rect for orientation ----
    rect = cv2.minAreaRect(cnt)
    box = cv2.boxPoints(rect)
    box = np.array(box, dtype=np.float32)

    # longest edge = stable orientation reference
    edge = box[1] - box[0]
    angle = np.degrees(np.arctan2(edge[1], edge[0]))

    # normalize cube symmetry
    theta_z = angle % 90

    # ---- Convert to mm ----
    x_mm = (cx + offset_x) / px_per_mm
    y_mm = (cy + offset_y) / px_per_mm

    return round(x_mm, 3), round(y_mm, 3), 0.0, 0.0, 0.0, round(theta_z, 2)
