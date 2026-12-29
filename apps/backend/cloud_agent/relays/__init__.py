"""The relays: what a sandbox reaches outside itself, one process and one listener for each.

``mcp``, ``github`` and ``model`` each have a package with their routes and what only they do. A
sandbox holds a placeholder for each, and never the credential the relay uses in its place.

Beside them are the parts a relay puts together, each a few functions that know no relay:
``placeholder`` names the sandbox, ``live_turn`` the turn it speaks for, ``limits`` what may be held
at once, ``bodies`` reads a request whole, and ``forwarding`` sends it on. A part raises what it
found, and the relay says so in the words and the status that its client reads. Routes of the API do
not import from here.
"""
