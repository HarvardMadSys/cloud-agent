"""The program that saves and restores a sandbox's workspace, run inside the sandbox.

A *restore point* is the state of the whole workspace at one moment. :mod:`.tree` reads the
workspace and compares two states, :mod:`.store` keeps contents and points in one SQLite database,
:mod:`.restoring` makes the workspace equal to a point, and :mod:`.program` is the command line.

It runs as the sandbox user, which no agent runs as, on files that agents own and may change or
swap at any moment. So every path is opened beneath the workspace without following a link
(:func:`.guest_files.open_beneath`), and the store is a directory only the sandbox user can enter.

Standard library only, Python 3.11: the host installs these modules into the sandbox.
"""
