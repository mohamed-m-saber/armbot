"""SDK mode: MoveIt (simulated controller) + the Robox SDK driver.

While this mode runs, customer programs control the arm through the
robox_interfaces API (/robox/move_joints, /robox/move_to, /robox/set_gripper,
/robox/home, /robox/stop, /robox/status, camera topics).
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    demo_launch_path = os.path.join(
        get_package_share_directory('robox_moveit_config'), 'launch', 'demo.launch.py')

    return LaunchDescription([
        # serial_port:=loop:// is a dry run: the full API works but no servo moves.
        DeclareLaunchArgument('serial_port', default_value='/dev/ttyAMA0'),
        DeclareLaunchArgument('enable_camera', default_value='true'),
        IncludeLaunchDescription(PythonLaunchDescriptionSource(demo_launch_path)),
        Node(
            package='robox_driver',
            executable='robox_driver',
            name='robox_driver',
            output='screen',
            parameters=[{
                'config_file': '/home/armbot/armbot/robot-config/arm_params.yaml',
                'serial_port': LaunchConfiguration('serial_port'),
                'enable_camera': ParameterValue(LaunchConfiguration('enable_camera'), value_type=bool),
            }],
        ),
    ])
