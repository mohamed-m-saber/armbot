import cv2
import numpy as np


def find_workspace(frame,
                   debug=False,
                   real_width_mm=200,
                   real_height_mm=170):

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    # Detect bright white workspace
    _, mask = cv2.threshold(
        gray,
        180,
        255,
        cv2.THRESH_BINARY
    )

    # Remove small white text/labels
    kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (7, 7)
    )

    mask = cv2.morphologyEx(
        mask,
        cv2.MORPH_OPEN,
        kernel
    )

    contours, _ = cv2.findContours(
        mask,
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_SIMPLE
    )

    if not contours:
        return None

    expected_ratio = real_width_mm / real_height_mm
    frame_area = frame.shape[0] * frame.shape[1]

    best_contour = None
    best_area = 0

    for contour in contours:

        area = cv2.contourArea(contour)

        if area < frame_area * 0.05:
            continue

        perimeter = cv2.arcLength(contour, True)

        approx = cv2.approxPolyDP(
            contour,
            0.02 * perimeter,
            True
        )

        # Must be rectangle
        if len(approx) != 4:
            if debug:
                print(f"Rejected corners={len(approx)}")
            continue

        # Must be convex
        if not cv2.isContourConvex(approx):
            if debug:
                print("Rejected non-convex")
            continue

        rect = cv2.minAreaRect(contour)

        width = rect[1][0]
        height = rect[1][1]

        if min(width, height) < 1:
            continue

        ratio = max(width, height) / min(width, height)

        if abs(ratio - expected_ratio) > 0.05:
            if debug:
                print(f"Rejected ratio={ratio:.3f}")
            continue

        # Area should nearly fill rectangle
        fill_ratio = area / (width * height)

        if fill_ratio < 0.92:
            if debug:
                print(f"Rejected fill={fill_ratio:.3f}")
            continue

        # Detect border interruptions
        expected_perimeter = 2 * (width + height)
        perimeter_ratio = perimeter / expected_perimeter

        if perimeter_ratio > 1.08:
            if debug:
                print(
                    f"Rejected perimeter={perimeter_ratio:.3f}"
                )
            continue

        if area > best_area:
            best_area = area
            best_contour = approx

    if best_contour is None:
        return None

    x, y, w, h = cv2.boundingRect(best_contour)

    px_per_mm_x = w / real_width_mm
    px_per_mm_y = h / real_height_mm

    px_per_mm = (
        px_per_mm_x +
        px_per_mm_y
    ) / 2.0

    workspace = (
        x,
        y,
        w,
        h,
        px_per_mm
    )

    if debug:

        vis = frame.copy()

        cv2.drawContours(
            vis,
            [best_contour],
            -1,
            (0, 255, 0),
            3
        )

        cv2.rectangle(
            vis,
            (x, y),
            (x + w, y + h),
            (255, 0, 0),
            2
        )

        cv2.putText(
            vis,
            f"{w}x{h}",
            (x, y - 10),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 0),
            2
        )

        cv2.imshow("Workspace Mask", mask)
        cv2.imshow("Workspace Detection", vis)

    return workspace
