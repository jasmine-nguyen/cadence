"""Running a command's `main(argv)` in a test."""


def command_exit_code(main, argv) -> int:
    """`main(argv)`'s exit code: its return value, or the code it exits with (None counts as 0)."""
    try:
        return main(argv) or 0
    except SystemExit as stop:
        return stop.code or 0
