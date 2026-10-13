from .rpa_multithreading_run import run_rpa_on_window
from .rpa_multi_platform_runner import execute_multi_platform_publish
from .rpa_platform_registry import get_task_start_publish_url

def run_publish_rpa_on_window(seq, ws_url, window_index, total, api_port, typing_speed, after_action,
    bitbrowser_id, task_config=None, screenshot_mgr=None, sys_logger=None, browser_args=None,
    stop_check=None, platform_callback=None, allowed_platforms=None, window_size_log_callback=None,
    rpa_timeout_config=None):
    def execute_with_config(page, seq):
        return execute_multi_platform_publish(page=page, seq=seq, task_config=task_config,
            typing_speed=typing_speed, screenshot_mgr=screenshot_mgr, sys_logger=sys_logger,
            stop_check=stop_check, platform_callback=platform_callback, preopened_publish_url=initial_publish_url,
            allowed_platforms=allowed_platforms, task_number=window_index, task_total=total,
            rpa_timeout_config=rpa_timeout_config)
    initial_publish_url = get_task_start_publish_url(task_config or {})
    return run_rpa_on_window(seq=seq, ws_url=ws_url, window_index=window_index, total=total, api_port=api_port,
        typing_speed=typing_speed, after_action=after_action, bitbrowser_id=bitbrowser_id,
        target_url=initial_publish_url, execute_function=execute_with_config, sys_logger=sys_logger,
        browser_args=browser_args, stop_check=stop_check, window_size_log_callback=window_size_log_callback,
        close_other_tabs=False)
