# Implements the Cao & Long 90-second Kubernetes pod-startup exclusion window
# to filter out cold-start CPU and memory initialization spikes from triggering false alarms.
class PodStartupFilter:
    # Initializes the configurable startup exclusion threshold, defaulting to 90 seconds.
    def __init__(self, startup_window_sec: float = 90.0):
        self.startup_window_sec = startup_window_sec

    # Checks whether a given pod uptime falls within the cold-start initialization window.
    def is_in_startup_window(self, pod_uptime_sec: float) -> bool:
        return pod_uptime_sec < self.startup_window_sec
