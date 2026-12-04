"""Archive-before-delete requests, and the fence their checkpoints carry.

:func:`request_delete` queues the stopped sandbox an administrator reviewed,
and :func:`worker_fence` binds a checkpoint to that request and its current
claim.
"""


async def request_delete(store, sandbox_id, **overrides):
    """Queue the exact stopped sandbox reviewed by an administrator."""
    detail = await store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None
    return await store.sandbox.request_admin_delete(
        **(
            {
                "sandbox_id": sandbox_id,
                "generation": detail.sandbox.generation,
                "container_id": detail.sandbox.container_id,
                "last_activity_at": detail.sandbox.last_activity_at,
                "actor_id": "admin:operator",
                "admin_ip": "127.0.0.1",
            }
            | overrides
        )
    )


def worker_fence(claim):
    """Bind every checkpoint to the immutable request and its current claim."""
    return {
        "sandbox_id": claim["id"],
        "request_id": claim["deletion_request_id"],
        "claim_token": claim["deletion_claim_token"],
        "generation": claim["generation"],
        "container_id": claim["container_id"],
    }
