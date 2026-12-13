import tkinter as tk
from tkinter import font, ttk, messagebox
import backend
import queue
import time

import cv2
from PIL import Image, ImageTk
import threading
import queue
import numpy as np

import os
os.environ['ROS_DOMAIN_ID'] = '0'

import tkinter as tk
from sensor_msgs.msg import Image
from cv_bridge import CvBridge
import rclpy
from rclpy.node import Node
from PIL import Image as PILImage, ImageTk
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy

class CameraManager(Node):
    def __init__(self, parent_frame, log_text, log_queue):
        rclpy.init(args=None)
        super().__init__('camera_manager_gui_node')

        self.parent_frame = parent_frame
        self.log_text = log_text
        self.log_queue = log_queue

        self.bridge = CvBridge()
        self.camera_label = None

        self.setup_camera_display()

        qos = QoSProfile(
        reliability=ReliabilityPolicy.BEST_EFFORT,
        history=HistoryPolicy.KEEP_LAST,
        depth=1,
        durability=DurabilityPolicy.VOLATILE,
    )
        self.image_sub = self.create_subscription(Image, 'detection_feed', self.image_callback, qos)
        self.get_logger().info("🖥️ Subscribed to detection_feed")
        self.log_message("Detection feed started")

    def setup_camera_display(self):
        camera_frame = tk.Frame(self.parent_frame, bg="#EEEDED", relief="solid", bd=1)
        camera_frame.pack(fill='both', expand=True, padx=10, pady=10)

        title_label = tk.Label(camera_frame, text="Detection Feed",
                               font=("Helvetica", 14, "bold"),
                               bg="#EEEDED", fg="#404680")
        title_label.pack(pady=(10, 5))

        self.camera_label = tk.Label(camera_frame, text="Waiting for feed...",
                                     bg="#EEEDED", fg="#666666",
                                     font=("Helvetica", 12))
        self.camera_label.pack(expand=True)

    def image_callback(self, msg):
        try:
            cv_image = self.bridge.imgmsg_to_cv2(msg, desired_encoding='bgr8')
            target_width = 840
            target_height = 560
            resized_frame = cv2.resize(cv_image, (target_width, target_height))
            rgb_frame = cv2.cvtColor(resized_frame, cv2.COLOR_BGR2RGB)
            pil_image = PILImage.fromarray(rgb_frame)
            photo = ImageTk.PhotoImage(pil_image)
            self.camera_label.configure(image=photo, text="")
            self.camera_label.image = photo
        except Exception as e:
            self.log_message(f"Feed error: {str(e)}")

    def log_message(self, message):
        self.log_queue.put(("Feed", "stdout", message))

    def shutdown(self):
        self.get_logger().info("Shutting down camera manager GUI node.")
        self.camera_label.configure(image="", text="Waiting for feed...")
        self.camera_label.image = None


# ---------------------------------------------------------------------------
# AI panel switcher — shows/hides AIPanel inside top_area
# ---------------------------------------------------------------------------

class AIPanelManager:
    """
    Manages swapping between the normal CameraManager view and the AIPanel.
    Holds a reference to the top_area frame so it can pack/forget children.
    """

    def __init__(self, top_area, log_queue):
        self.top_area  = top_area
        self.log_queue = log_queue
        self._ai_panel = None          # AIPanel instance, or None

    def show_ai_panel(self):
        """Hide the ROS detection feed, show the AI panel."""
        # Hide everything currently packed in top_area
        for child in self.top_area.winfo_children():
            child.pack_forget()

        # Import here to avoid circular dep and to keep things lazy
        from ai_panel import AIPanel
        self._ai_panel = AIPanel(self.top_area, self.log_queue)

    def hide_ai_panel(self):
        """Destroy AI panel and restore normal children in top_area."""
        if self._ai_panel:
            self._ai_panel.destroy()
            self._ai_panel = None

        # Re-pack whatever was hidden (camera frame is the only child normally)
        for child in self.top_area.winfo_children():
            child.pack(fill='both', expand=True, padx=10, pady=10)

    def is_active(self):
        return self._ai_panel is not None


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

def create_main_window():
    root = tk.Tk()
    root.geometry("1000x980")
    root.title("Robox Robotics AI Kit")
    root.configure(bg="#F8F9FA")

    setup_styles()

    log_queue = queue.Queue()

    sidebar = ttk.Frame(root, style="Sidebar.TFrame", width=300)
    sidebar.pack(side='left', fill='y')
    sidebar.pack_propagate(False)

    main_area = ttk.Frame(root, style="Main.TFrame")
    main_area.pack(side='right', fill='both', expand=True)

    top_area = ttk.Frame(main_area, style="Main.TFrame")
    top_area.pack(side='top', fill='both', expand=True)

    log_area = ttk.Frame(main_area, style="Main.TFrame")
    log_area.pack(side='bottom', fill='x')

    # Log widget
    log_label = ttk.Label(log_area, text="Real-time Output", style="Mode.TLabelframe.Label")
    log_label.pack(anchor="w", padx=8, pady=(4, 0))

    log_frame = tk.Frame(log_area, bg="#F0F0F0")
    log_frame.pack(fill='x', padx=8, pady=6)

    log_text = tk.Text(log_frame, height=12, bg="#F0F0F0", relief="solid", bd=1, wrap=tk.WORD)
    scrollbar = tk.Scrollbar(log_frame, orient=tk.VERTICAL, command=log_text.yview)
    log_text.configure(yscrollcommand=scrollbar.set)
    log_text.pack(side=tk.LEFT, fill='both', expand=True)
    scrollbar.pack(side=tk.RIGHT, fill='y')

    # ROS camera manager (normal mode)
    camera_manager = CameraManager(top_area, log_text, log_queue)

    def run_ros_spin():
        while rclpy.ok():
            rclpy.spin_once(camera_manager, timeout_sec=0.05)

    threading.Thread(target=run_ros_spin, daemon=True).start()

    # AI panel manager
    ai_panel_mgr = AIPanelManager(top_area, log_queue)

    # Sidebar header
    header_frame = tk.Frame(sidebar, bg="#404680", height=60)
    header_frame.pack(fill='x', pady=0)
    header_frame.pack_propagate(False)

    title_label = tk.Label(header_frame, text="Armbot",
                           font=("Helvetica", 16, "bold"),
                           bg="#404680", fg="#ECF0F1")
    title_label.pack(pady=2)

    create_sidebar_sections(sidebar, log_text, log_queue, camera_manager, ai_panel_mgr)

    log_text.insert(tk.END, "Welcome to Robox Robotics AI Kit Control Panel\n")
    log_text.insert(tk.END, "Select a mode and click Execute to begin\n")
    log_text.insert(tk.END, "Real-time launch file output will appear below\n")
    log_text.insert(tk.END, "Device detection is running in background...\n")
    log_text.insert(tk.END, "=" * 50 + "\n")

    root.after(100, backend.process_log_queue, log_text, log_queue, root)

    def on_closing():
        ai_panel_mgr.hide_ai_panel()
        rclpy.shutdown()
        camera_manager.shutdown()
        root.quit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_closing)
    return root


# ---------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------
'''
class DeviceLED(tk.Canvas):
    def __init__(self, parent, device_name, width=20, height=20):
        super().__init__(parent, width=width, height=height, highlightthickness=0)
        self.device_name = device_name
        self.width = width
        self.height = height
        self.is_connected = False
        self.blink_state = False
        self.blink_job = None
        self.configure(bg=parent.cget('bg'))
        self.draw_led()

    def draw_led(self):
        self.delete("all")
        radius = min(self.width, self.height) // 2 - 2
        cx, cy = self.width // 2, self.height // 2
        if self.is_connected:
            color = "#27AE60"
            self.create_oval(cx-radius, cy-radius, cx+radius, cy+radius,
                             fill=color, outline="#1E8449", width=2)
        else:
            color = "#E74C3C" if self.blink_state else "#C0392B"
            self.create_oval(cx-radius, cy-radius, cx+radius, cy+radius,
                             fill=color, outline="#A93226", width=2)

    def set_connected(self, connected):
        self.is_connected = connected
        if connected:
            if self.blink_job:
                self.after_cancel(self.blink_job)
                self.blink_job = None
            self.draw_led()
        else:
            if not self.blink_job:
                self.start_blinking()

    def start_blinking(self):
        self.blink_state = not self.blink_state
        self.draw_led()
        self.blink_job = self.after(500, self.start_blinking)
'''

class RoundedButton(tk.Canvas):
    def __init__(self, parent, text, command, bg_color="#4A90E2", hover_color="#357ABD",
                 text_color="white", width=200, height=45, corner_radius=15):
        super().__init__(parent, width=width, height=height, highlightthickness=0)
        self.command = command
        self.original_bg_color = bg_color
        self.bg_color = bg_color
        self.hover_color = hover_color
        self.text_color = text_color
        self.corner_radius = corner_radius
        self.width = width
        self.height = height
        self.text = text
        self.enabled = True
        self.last_click_time = 0
        self.configure(bg=parent.cget('bg'))
        self.draw_button()
        self.bind("<Button-1>", self.on_click)
        self.bind("<Enter>", self.on_enter)
        self.bind("<Leave>", self.on_leave)

    def draw_button(self):
        self.delete("all")
        color = self.bg_color if self.enabled else "#CCCCCC"
        self.create_rounded_rectangle(2, 2, self.width-2, self.height-2,
                                      self.corner_radius, fill=color, outline="")
        text_color = self.text_color if self.enabled else "#666666"
        self.create_text(self.width // 2, self.height // 2, text=self.text,
                         fill=text_color, font=("Helvetica", 11, "bold"))

    def create_rounded_rectangle(self, x1, y1, x2, y2, radius, **kwargs):
        points = []
        for x, y in [(x1, y1+radius), (x1, y1), (x1+radius, y1),
                     (x2-radius, y1), (x2, y1), (x2, y1+radius),
                     (x2, y2-radius), (x2, y2), (x2-radius, y2),
                     (x1+radius, y2), (x1, y2), (x1, y2-radius)]:
            points.extend([x, y])
        return self.create_polygon(points, smooth=True, **kwargs)

    def on_click(self, event):
        if self.enabled and self.command:
            current_time = time.time()
            if current_time - self.last_click_time >= 5:
                self.last_click_time = current_time
                self.command()
                self.set_enabled(False)
                self.after(5000, lambda: self.set_enabled(True))
            else:
                messagebox.showinfo("Cooldown", "Please wait 5 seconds before clicking again.")

    def on_enter(self, event):
        if self.enabled:
            self.bg_color = self.hover_color
            self.draw_button()

    def on_leave(self, event):
        if self.enabled:
            self.bg_color = self.original_bg_color
            self.draw_button()

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.bg_color = self.original_bg_color if enabled else "#CCCCCC"
        self.draw_button()


def setup_styles():
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("Sidebar.TFrame", background="#404680")
    style.configure("Main.TFrame", background="#EEEDED")
    style.configure("Mode.TLabelframe", background="#EEEDED", borderwidth=1, relief="flat")
    style.configure("Mode.TLabelframe.Label",
                    font=("Helvetica", 14, "bold"), foreground="#404680",
                    background="#EEEDED", padding=(20, 8, 20, 4))
    style.configure("TLabel", background="#EEEDED", foreground="#34495E", font=("Helvetica", 8))
    style.configure("Sidebar.TLabel", background="#404680", foreground="#EEEDED",
                    font=("Helvetica", 16, "bold"))
    style.configure("TCombobox", fieldbackground="#EEEDED", background="#EEEDED",
                    borderwidth=5, relief="flat")
    style.map("TCombobox",
              fieldbackground=[("readonly", "#EEEDED")],
              selectbackground=[("readonly", "#3498DB")])
    style.configure("TCheckbutton", background="#EEEDED", foreground="#34495E",
                    font=("Helvetica", 8), focuscolor="none")
    style.map("TCheckbutton",
              background=[("active", "#EEEDED"), ("selected", "#EEEDED")],
              foreground=[("active", "#2980B9")])


def build_color_stacking_widgets(parent):
    stacking_frame = ttk.Frame(parent, style="TFrame")
    stacking_frame.pack(pady=3, fill='x', padx=5)
    stacking_combos = {}
    priority_options = ["1", "2", "3"]
    colors = ["Red   ", "Green", "Blue  "]
    color_codes = {"Red   ": "#E74C3C", "Green": "#27AE60", "Blue  ": "#3498DB"}
    for color in colors:
        row = ttk.Frame(stacking_frame, style="TFrame")
        row.pack(anchor="w", pady=1, fill='x')
        tk.Frame(row, bg=color_codes[color], width=15, height=15).pack(side="left", padx=(0, 8))
        ttk.Label(row, text=f"{color}:", style="TLabel").pack(side="left", padx=3)
        combo = ttk.Combobox(row, values=priority_options, width=6, state="readonly")
        combo.pack(side="left", padx=3)
        stacking_combos[color] = combo
    return stacking_combos


def build_color_tracking_widgets(parent, tracking_subwidgets):
    style = ttk.Style()
    style.configure("TCheckbutton", background="#EEEDED")
    style.configure("TFrame", background="#EEEDED")
    tracking_frame = ttk.Frame(parent, style="TFrame")
    tracking_frame.pack(pady=3, fill='x', padx=5)
    colors = ["Red   ", "Green", "Blue  "]
    color_codes = {"Red   ": "#E74C3C", "Green": "#27AE60", "Blue  ": "#3498DB"}
    selected_color = tk.StringVar()
    for color in colors:
        row = ttk.Frame(tracking_frame, style="TFrame")
        row.pack(anchor="w", pady=1, fill='x')
        tk.Frame(row, bg=color_codes[color], width=15, height=15).pack(side="left", padx=(0, 8))
        btn = ttk.Radiobutton(row, text=color, variable=selected_color,
                              value=color, style="TCheckbutton")
        btn.pack(side="left", padx=3)
        tracking_subwidgets[color] = btn
    return tracking_frame


def execute_btn(mode_frame, mode, execute_buttons, stacking_combos, process_handles,
                tracking_subwidgets, log_text, log_queue, ai_panel_mgr):
    button_frame = tk.Frame(mode_frame, bg="#EEEDED")
    button_frame.pack(pady=5, fill='x')

    def on_execute(m=mode):
        # If switching away from AI mode, tear down the panel first
        if ai_panel_mgr.is_active() and m != "AI":
            ai_panel_mgr.hide_ai_panel()

        # If switching TO AI mode, show the panel (backend handles the process)
        if m == "AI":
            ai_panel_mgr.show_ai_panel()

        backend.activate_b(m, process_handles, stacking_combos, tracking_subwidgets,
                           execute_buttons, log_text, log_queue)

    btn = RoundedButton(
        button_frame,
        text="Execute",
        command=on_execute,
        bg_color="#4A90E2",
        hover_color="#357ABD",
        width=150,
        height=35
    )
    btn.pack(pady=1)
    execute_buttons[mode] = btn


def quit_btn(sidebar, process_handles, execute_buttons, log_text, log_queue,
             camera_manager, ai_panel_mgr):
    button_container = tk.Frame(sidebar, bg="#404680")
    button_container.pack(pady=1, padx=15, fill='x')

    def on_quit():
        ai_panel_mgr.hide_ai_panel()
        backend.quit_b(process_handles, log_text)
        backend.quit_f(execute_buttons)
        camera_manager.shutdown()

    # Side by side (one row) so the sidebar still fits a 1024-px-high screen
    # with all modes listed.
    RoundedButton(button_container, text="Quit", command=on_quit,
                  bg_color="#E74C3C", hover_color="#C0392B", width=122, height=40).pack(side="left", pady=2, padx=(0, 3))

    RoundedButton(button_container, text="Clear Log",
                  command=lambda: backend.clear_log(log_text),
                  bg_color="#F39C12", hover_color="#E67E22", width=122, height=40).pack(side="left", pady=2, padx=(3, 0))


def create_sidebar_sections(sidebar, log_text, log_queue, camera_manager, ai_panel_mgr):
    stacking_combos    = {}
    tracking_subwidgets = {}
    process_handles    = {}
    execute_buttons    = {}

    modes = [
        "\n  Color Sorting",
        "\n  Color Stacking",
        "\n  Color Tracking",
        "\n  QR Detection",
        "\n  Joystick",
        "\n  AI",
        "\n  Hand Gesture",
        # SDK Mode is hidden for now. Its code stays in place (robox_driver,
        # robox_interfaces, dashboard/launch/sdk_mode.launch.py); to show the
        # button again, remove the "#" from the next line.
        # "\n  SDK Mode",
    ]

    for mode in modes:
        mode_container = tk.Frame(sidebar, bg="#404680")
        mode_container.pack(pady=0.5, padx=8, fill='x')

        mode_frame = ttk.LabelFrame(mode_container, text=mode,
                                    style="Mode.TLabelframe", padding=0.5)
        mode_frame.pack(fill='x')

        #if mode == "\n  Color Stacking":
            #stacking_combos.update(build_color_stacking_widgets(mode_frame))
        if mode == "\n  Color Tracking":
            build_color_tracking_widgets(mode_frame, tracking_subwidgets)

        execute_btn(mode_frame, mode.strip(), execute_buttons, stacking_combos,
                    process_handles, tracking_subwidgets, log_text, log_queue, ai_panel_mgr)

    quit_btn(sidebar, process_handles, execute_buttons, log_text, log_queue,
             camera_manager, ai_panel_mgr)
