"""The relays: what a sandbox reaches outside itself, one process and one listener for each.

``mcp``, ``github`` and ``model`` each have a package with their routes and what only they do. A
sandbox holds a placeholder for each, and never the credential the relay uses in its place. Routes
of the API do not import from here.
"""
