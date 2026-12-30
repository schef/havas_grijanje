if __name__ == "__main__":
    import credentials
    from machine import Pin
    for pin, off_level in getattr(credentials, 'safe_output_levels', ()):
        Pin(pin, Pin.OUT, value=off_level)
    import app_update
    has_application = app_update.prepare_boot()
    if has_application or getattr(credentials, 'console_only', False):
        import remote_console
        remote_console.run()
    else:
        import runner
        runner.run()
