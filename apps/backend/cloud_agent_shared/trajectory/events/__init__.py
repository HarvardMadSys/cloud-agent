"""The records that a turn's events stand for.

The adapters of the runtimes say what a turn did as events. The host makes records of them as it
sends them (:class:`~cloud_agent_shared.trajectory.events.reader.EventReader`), and the control
plane does for the turns that were stored as events. An adapter that writes records itself needs
none of this, and the package goes with the last one that does not.
"""
