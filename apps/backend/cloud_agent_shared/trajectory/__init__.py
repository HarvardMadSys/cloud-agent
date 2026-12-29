"""What a turn did: a log of records, and the spans they add up to.

:mod:`~cloud_agent_shared.trajectory.records` are written, once each and in order, as things happen.
:mod:`~cloud_agent_shared.trajectory.spans` are read. :mod:`~cloud_agent_shared.trajectory.facts`
names the small values a span can hold, and :mod:`~cloud_agent_shared.trajectory.stages` the stages
of a turn's startup, with what times them.
"""
