import cv2
import numpy as np
from color_pose_publisher.pose_estimation import estimate_pose

def detect_single_closest_cube(
    roi_frame,
    px_per_mm,
    offset_x,
    offset_y,
    color_priorities={'Red': 1, 'Blue': 2, 'Green': 3}
):
    hsv = cv2.cvtColor(roi_frame, cv2.COLOR_BGR2HSV)

    # ---- Lighting normalization ----
    h, s, v = cv2.split(hsv)
    clahe = cv2.createCLAHE(2.0, (8, 8))
    v = clahe.apply(v)
    hsv = cv2.merge([h, s, v])

    colors = {
        'Red': [
            ([0, 120, 70], [10, 255, 255]),
            ([170, 120, 70], [180, 255, 255])
        ],
        'Green': [
            ([35, 50, 50], [85, 255, 255])
        ],
        'Blue': [
            ([90, 70, 40], [140, 255, 255])
        ]
    }

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))

    # Sort colors by priority so we check Red first, then Blue, then Green
    sorted_colors = sorted(colors.items(), key=lambda item: color_priorities[item[0]])

    for color_name, ranges in sorted_colors:
        mask = None
        for lower, upper in ranges:
            lower = np.array(lower, dtype=np.uint8)
            upper = np.array(upper, dtype=np.uint8)
            m = cv2.inRange(hsv, lower, upper)
            mask = m if mask is None else cv2.bitwise_or(mask, m)

        # Clean mask
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)

        contours, _ = cv2.findContours(
            mask,
            cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_SIMPLE
        )

        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < 1500:
                continue

            rect = cv2.minAreaRect(cnt)
            (cx, cy), (w, h), angle = rect

            if w < 5 or h < 5:
                continue

            rect_area = w * h
            if rect_area <= 0:
                continue

            fill = area / rect_area
            if fill < 0.75:
                continue

            pose = estimate_pose(cnt, px_per_mm, offset_x, offset_y)
            if pose is None:
                continue

            x_mm, y_mm, _, _, _, theta_z = pose

            # Return immediately — this is the highest-priority color found
            return (x_mm, y_mm, theta_z, color_name)

    return None
