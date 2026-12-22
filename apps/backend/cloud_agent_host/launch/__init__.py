"""What each platform capability adds to one member's CLI launch, one *facet* per module.

A facet states what forces a new CLI process, what the trusted host does in the
container before the CLI starts, what the CLI's environment gets, and which values
output must never show. It knows nothing of which CLI runs.
"""
