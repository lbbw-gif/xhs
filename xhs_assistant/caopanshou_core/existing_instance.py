"""Host restriction: attach without launching or reconfiguring an environment.

Pinned DrissionPage 4.1.0.17 Chromium.__init__ tests _ua_set solely to decide
whether a headless-mode mismatch should trigger quit/relaunch. This local flag
does NOT set a User-Agent argument or send a fingerprint/page command.
"""


def existing_options():
    from DrissionPage import ChromiumOptions
    options=ChromiumOptions(read_file=False).existing_only().new_env(False)
    # Prevent the dependency's headless mismatch restart branch. No user-agent
    # override is supplied, and all browser fingerprint settings stay untouched.
    options._ua_set=True
    return options
