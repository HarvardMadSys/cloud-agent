"""Repository environments saved through the real store, and jobs that select one.

:func:`save` stores an environment with test defaults, and :func:`job` queues
a job that selects it at its current revision.
"""

from __future__ import annotations

from cloud_agent_shared.environment import EnvironmentScripts


async def save(
    store,
    *,
    owner="alice",
    repo="org/repo",
    name="Development",
    revision=0,
    environment_id=None,
    variables=None,
    script="install",
):
    return await store.environments.save_environment(
        owner,
        repo=repo,
        name=name,
        environment_id=environment_id,
        revision=revision,
        document=EnvironmentScripts(setup_script=script if repo else "").model_dump(),
        edits=variables or [],
    )


async def job(store, env):
    return await store.conversation_commands.create_job(
        user_id="alice",
        repo=env["repo"],
        task_prompt="work",
        runtime="claude-code",
        model="test-model",
        environment_selection={
            "environment_id": env["id"],
            "environment_id_provided": True,
            "environment_revision": env["revision"],
        },
    )
