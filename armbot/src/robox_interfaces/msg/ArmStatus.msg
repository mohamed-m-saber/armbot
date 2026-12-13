# Published on /robox/status. Positions are the COMMANDED positions: the
# servos give no position feedback, so this is where the arm was told to be.

std_msgs/Header header

# "starting" | "idle" | "moving" | "stopped" | "error"
string state

# Arm joints in radians, order: joint_one, joint_two, joint_three, joint_four, joint_five
string[] joint_names
float64[] joint_positions

# Gripper: 0.0 = fully open ... 1.0 = fully closed
float64 gripper

# True once MoveIt and the trajectory controller are available
bool motion_ready
bool camera_ready

# Last error or warning message ("" if none)
string message
