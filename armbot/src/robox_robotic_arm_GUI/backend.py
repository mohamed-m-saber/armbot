import subprocess
import os
import signal
import threading
import queue
import tkinter as tk
from tkinter import messagebox
import time



def log_output_reader(process, mode_name, log_queue):
    """Thread function to read process output and put it in queue"""
    try:
        while True:
            output = process.stdout.readline()
            if output == '' and process.poll() is not None:
                break
            if output:
                log_queue.put((mode_name, "stdout", output.strip()))
        
        # Read any remaining stderr
        stderr_output = process.stderr.read()
        if stderr_output:
            log_queue.put((mode_name, "stderr", stderr_output.strip()))
            
    except Exception as e:
        log_queue.put((mode_name, "error", f"Error reading output: {str(e)}"))


def process_log_queue(log_text, log_queue, root):
    """Process items from the log queue and update the text widget"""
    try:
        while True:
            mode_name, stream_type, message = log_queue.get_nowait()
            
            if stream_type == "stdout":
                log_text.insert(tk.END, f"[{mode_name}] {message}\n")
            elif stream_type == "stderr":
                log_text.insert(tk.END, f"[{mode_name}] ERROR: {message}\n")
            elif stream_type == "error":
                log_text.insert(tk.END, f"[{mode_name}] SYSTEM ERROR: {message}\n")
            
            # Auto-scroll to bottom
            log_text.see(tk.END)
            
            # Limit log size (keep last 1000 lines)
            lines = log_text.get("1.0", tk.END).split('\n')
            if len(lines) > 1000:
                log_text.delete("1.0", f"{len(lines)-1000}.0")
                
    except queue.Empty:
        pass
    except Exception as e:
        print(f"Error processing log queue: {e}")
    
    # Schedule next check
    root.after(100, process_log_queue, log_text, log_queue, root)


def send_tracking_param(color, log_text):
    command = f"source /opt/ros/jazzy/setup.bash && source ~/armbot/install/setup.bash && ros2 param set /color_tracking_pub target_color {color.strip()}"
    print(f"🔧 Setting param: {command}")
    log_text.insert(tk.END, f"🔧 Setting target_color = {color.strip()}\n")

    try:
        result = subprocess.run(
            ["bash", "-c", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10
        )

        log_text.insert(tk.END, f"📊 Return code: {result.returncode}\n")

        if result.returncode == 0:
            output = result.stdout.strip() or "✅ Parameter set successfully"
            log_text.insert(tk.END, f"✅ {output}\n")
            
            verify_command = f"source /opt/ros/jazzy/setup.bash && source ~/armbot/install/setup.bash && ros2 param get /color_tracking_pub target_color"
            try:
                verify_result = subprocess.run(
                    ["bash", "-c", verify_command],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=5
                )
                
                if verify_result.returncode == 0:
                    log_text.insert(tk.END, f"✅ Verification: {verify_result.stdout.strip()}\n")
                else:
                    log_text.insert(tk.END, f"⚠️ Verification failed: {verify_result.stderr.strip()}\n")
            except subprocess.TimeoutExpired:
                log_text.insert(tk.END, f"⏱️ Verification timed out\n")
                
        else:
            error_output = result.stderr.strip() or "❌ Unknown error occurred"
            log_text.insert(tk.END, f"❌ {error_output}\n")

    except subprocess.TimeoutExpired:
        log_text.insert(tk.END, f"⏱️ Command timed out\n")
    except Exception as e:
        log_text.insert(tk.END, f"❌ Exception: {str(e)}\n")

    log_text.see(tk.END)


def send_stacking_params(priorities, log_text):
    for color, priority in priorities.items():
        param_name = f"{color.lower().strip()}_priority"
        command = f"source /opt/ros/jazzy/setup.bash && source ~/armbot/install/setup.bash && ros2 param set /ppc_action_client_stacking {param_name} {priority}"
        
        log_text.insert(tk.END, f"🔧 Setting {param_name} = {priority}\n")

        try:
            result = subprocess.run(
                ["bash", "-c", command],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10
            )

            log_text.insert(tk.END, f"📊 Return code: {result.returncode}\n")

            if result.returncode == 0:
                output = result.stdout.strip() or "✅ Parameter set successfully"
                log_text.insert(tk.END, f"✅ {output}\n")
                
                verify_command = f"source /opt/ros/jazzy/setup.bash && source ~/armbot/install/setup.bash && ros2 param get /ppc_action_client_stacking {param_name}"
                try:
                    verify_result = subprocess.run(
                        ["bash", "-c", verify_command],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=5
                    )
                    
                    if verify_result.returncode == 0:
                        log_text.insert(tk.END, f"✅ Verification: {verify_result.stdout.strip()}\n")
                    else:
                        log_text.insert(tk.END, f"⚠️ Verification failed: {verify_result.stderr.strip()}\n")
                except subprocess.TimeoutExpired:
                    log_text.insert(tk.END, f"⏱️ Verification timed out\n")
                    
            else:
                error_output = result.stderr.strip() or "❌ Unknown error occurred"
                log_text.insert(tk.END, f"❌ {error_output}\n")

        except subprocess.TimeoutExpired:
            log_text.insert(tk.END, f"⏱️ Command timed out\n")
        except Exception as e:
            log_text.insert(tk.END, f"❌ Exception: {str(e)}\n")

        log_text.see(tk.END)
        time.sleep(0.5)


def operate(command, selected_mode, process_handles, log_text, log_queue):
    print(f"🚀 Launching: {command}")
    log_text.insert(tk.END, f"🚀 Launching: {selected_mode}\n")
    log_text.see(tk.END)

    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "xcb"
    env["RMW_IMPLEMENTATION"] = "rmw_cyclonedds_cpp"
    env["ROS_DOMAIN_ID"] = "0"
    env["DISPLAY"] = os.environ.get("DISPLAY", ":0")

    try:
        proc = subprocess.Popen(
            ["bash", "-c", command],
            preexec_fn=os.setsid,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            universal_newlines=True,
            env=env
        )

        process_handles[selected_mode] = proc

        threading.Thread(
            target=log_output_reader,
            args=(proc, selected_mode, log_queue),
            daemon=True
        ).start()

    except Exception as e:
        log_text.insert(tk.END, f"❌ Error starting {selected_mode}: {str(e)}\n")

    log_text.see(tk.END)


def activate_b(selected_mode, process_handles, stacking_combos, tracking_subwidgets, execute_buttons, log_text, log_queue):
    print(f"▶️ Executing {selected_mode}")
    log_text.insert(tk.END, f"▶️ Executing {selected_mode}\n")
    log_text.see(tk.END)

    base_cmd = "source /opt/ros/jazzy/setup.bash && source ~/armbot/install/setup.bash"

    # Stop all currently running processes
    for mode, proc in process_handles.items():
        if proc.poll() is None:
            log_text.insert(tk.END, f"🛑 Stopping {mode}\n")
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
    process_handles.clear()

    if selected_mode == "Color Stacking":
        selected_values = [combo.get() for combo in stacking_combos.values()]
        if "" in selected_values:
            messagebox.showerror("Incomplete", "Please select a priority for each color.")
            return
        if len(set(selected_values)) != len(selected_values):
            messagebox.showerror("Duplicate Priority", "Each priority must be unique.")
            return

        priorities = {color: stacking_combos[color].get() for color in stacking_combos}
        launch_args = " ".join([
            f"{color.lower().strip()}_priority:={priority}"
            for color, priority in priorities.items()
        ])
        command = f"{base_cmd} && ros2 launch dashboard color_stacking.launch.py {launch_args}"

        log_text.insert(tk.END, f"✔️ Stacking Priorities: {priorities}\n")
        operate(command, selected_mode, process_handles, log_text, log_queue)
        activate_f(selected_mode, execute_buttons)
        messagebox.showinfo("Executed", f"It's prefered to put the Red cube in the middle of the workspace")

    elif selected_mode == "Color Tracking":
        selected_color = None
        for color, btn in tracking_subwidgets.items():
            if btn.instate(["selected"]):
                selected_color = color
                break

        if not selected_color:
            messagebox.showerror("Error", "Please select a color to track")
            return

        command = f"{base_cmd} && ros2 launch dashboard color_tracking.launch.py target_color:={selected_color}"
        log_text.insert(tk.END, f"🎯 Tracking color: {selected_color}\n")
        operate(command, selected_mode, process_handles, log_text, log_queue)
        activate_f(selected_mode, execute_buttons)

    # ✅ AI mode — activate virtualenv, navigate to script dir, run main.py
    elif selected_mode == "AI":
        command = (
    "source ~/armbot/venv/bin/activate && "
    "cd ~/armbot/src/AI && "
    "python3 ai_gui.py && "
    "ros2 launch dashboard ai.launch.py"
                  )
        log_text.insert(tk.END, "🤖 Starting AI mode (virtualenv)...\n")
        operate(command, selected_mode, process_handles, log_text, log_queue)
        activate_f(selected_mode, execute_buttons)

    # ✅ Hand Gesture mode
    elif selected_mode == "Hand Gesture":
        command = f"{base_cmd} && ros2 launch dashboard gesture.launch.py"
        operate(command, selected_mode, process_handles, log_text, log_queue)
        activate_f(selected_mode, execute_buttons)

    else:
        command = f"{base_cmd} && ros2 launch dashboard {selected_mode.lower().replace(' ', '_')}.launch.py"
        operate(command, selected_mode, process_handles, log_text, log_queue)
        activate_f(selected_mode, execute_buttons)

    log_text.see(tk.END)


def activate_f(selected_mode, execute_buttons):
    """Update button states after execution"""
    for mode, btn in execute_buttons.items():
        if mode == selected_mode:
            btn.text = "Running"
            btn.original_bg_color = "#27AE60"
            btn.bg_color = "#27AE60"
            btn.hover_color = "#229954"
            btn.set_enabled(True)
        else:
            btn.set_enabled(False)
        btn.draw_button()


def quit_b(process_handles, log_text):
    """Stop all running processes"""
    print("▶️ Quitting all modes")
    log_text.insert(tk.END, "▶️ Quitting all modes\n")
    log_text.see(tk.END)

    for mode, proc in process_handles.items():
        if proc.poll() is None:
            print(f"🛑 Stopping {mode}")
            log_text.insert(tk.END, f"🛑 Stopping {mode}\n")
            log_text.see(tk.END)
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
    process_handles.clear()
    log_text.insert(tk.END, "✅ All processes stopped\n")
    log_text.see(tk.END)


def quit_f(execute_buttons):
    """Re-enable all execute buttons and restore original state"""
    for btn in execute_buttons.values():
        btn.text = "Execute"
        btn.original_bg_color = "#4A90E2"
        btn.bg_color = "#4A90E2"
        btn.hover_color = "#357ABD"
        btn.set_enabled(True)
        btn.draw_button()


def clear_log(log_text):
    """Clear the log text widget"""
    log_text.delete("1.0", tk.END)
    log_text.insert(tk.END, "Log cleared\n")
    log_text.insert(tk.END, "=" * 50 + "\n")
