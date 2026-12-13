"""
Computer Vision Utilities for Robot Workspace Detection
"""

import cv2
import numpy as np
from pyzbar.pyzbar import decode


def load_calibration(file_path='camera_calibration_data.npz'):
    """Load camera calibration data"""
    data = np.load(file_path)
    return data['camera_matrix'], data['dist_coeffs']


def undistort_image(img, cam_mtx, dist):
    """Remove camera distortion from image"""
    h, w = img.shape[:2]
    new_mtx, roi = cv2.getOptimalNewCameraMatrix(cam_mtx, dist, (w, h), 0, (w, h))  # alpha=0
    undist = cv2.undistort(img, cam_mtx, dist, None, new_mtx)
    return undist, new_mtx, roi  # no crop, same size as input


def find_workspace(frame, real_w=200, real_h=170):
    """Detect workspace boundaries in frame"""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    thresh = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, 
                                   cv2.THRESH_BINARY, 25, -10)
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
    """Estimate object pose from contour"""
    if not cnt.any() or px_per_mm <= 0:
        return (None, None, None)
    rect = cv2.minAreaRect(cnt)
    (cx, cy), (w, h), angle = rect
    angle = (angle + 90) if w < h else angle
    return round(cx/px_per_mm, 1), round(cy/px_per_mm, 1), round((angle % 360) % 90, 1)


def detect_qr_codes(roi, px_per_mm, ox, oy):
    """Detect and decode QR codes in workspace"""
    detected, seen = [], []
    enhanced = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(8,8)).apply(
        cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY))
    
    for obj in decode(roi) + decode(cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)):
        try:
            label = obj.data.decode('utf-8').strip().upper()
            if not any(k in label.lower() for k in ['bin', 'blue', 'red', 'green']):
                continue
            
            pts = np.array([(p.x, p.y) for p in obj.polygon], dtype=np.int32) if obj.polygon and len(obj.polygon) >= 4 else \
                  np.array([(obj.rect.left, obj.rect.top), (obj.rect.left+obj.rect.width, obj.rect.top), 
                           (obj.rect.left+obj.rect.width, obj.rect.top+obj.rect.height), 
                           (obj.rect.left, obj.rect.top+obj.rect.height)])
            
            center = (pts[:,0].mean(), pts[:,1].mean())
            if any(np.linalg.norm(np.array(center) - np.array(s)) < 40 for s in seen):
                continue
            seen.append(center)
            
            cv2.polylines(roi, [pts], True, (255,255,0), 4)
            cv2.putText(roi, label, (pts[0][0], pts[0][1]-10), 
                       cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255,255,0), 3)
            
            x_mm, y_mm, theta = estimate_pose(pts, px_per_mm, ox, oy)
            if x_mm:
                detected.append({
                    'type': 'QR', 
                    'label': label, 
                    'x_mm': x_mm, 
                    'y_mm': y_mm, 
                    'theta_z': theta
                })
        except:
            continue
    return detected


def detect_colored_cubes(roi, px_per_mm, ox, oy):
    """Detect colored cubes using HSV color segmentation"""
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
                detected.append({
                    'type': 'Cube', 
                    'label': name, 
                    'x_mm': x_mm, 
                    'y_mm': y_mm, 
                    'theta_z': theta
                })
    return detected
