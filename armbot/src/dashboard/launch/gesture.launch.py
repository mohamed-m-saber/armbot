from launch import LaunchDescription
from launch.actions import ExecuteProcess
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory
import os


def generate_launch_description():
    
    return LaunchDescription([
     
        # Action Server node: print() only, ROS logs to file
        Node(
            package='operation_handler',
            executable='gesture_controller',
            name='gesture_controller',
            output='log',
            prefix='stdbuf -oL'
        ),

        # Action Client node: print() only, ROS logs to file
        Node(
            package='operation_handler',
            executable='hand_gesture',
            name='hand_gesture',
            output='log',
            prefix='stdbuf -oL'
        ),
    ])
