"""The calls one program of this service makes to another, declared once for both sides.

:mod:`~cloud_agent_shared.contract.call` is what a call says. Every other module here holds one
group of calls with the types they carry. A host imports them in the child it starts for each turn,
so none imports an HTTP library.
"""
