"""Reconstructed original screen lookup. Calling it creates a hidden Tk root."""


def get_primary_screen_info(sys_logger):
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        screen_width = root.winfo_screenwidth()
        screen_height = root.winfo_screenheight()
        root.destroy()
        available_width = screen_width
        available_height = screen_height - 40
        return dict(width=screen_width, height=screen_height,
                    available_width=available_width, available_height=available_height)
    except Exception as e:
        sys_logger.debug(f'⚠️ 无法通过 tkinter 获取屏幕尺寸，使用默认值 1920x1040: {e}')
        return dict(width=1920, height=1080, available_width=1920, available_height=1040)
