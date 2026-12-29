"""SQL shared by the repositories that end an owner's model connection."""

from __future__ import annotations

#: Erases the key and marks the connection deleted; a process started with it is released.
DELETE_CONNECTION_SQL = """
UPDATE agent_model_connections
SET deleted_at = NOW(), enabled = FALSE, api_key_ciphertext = NULL,
    credential_revision = credential_revision + 1,
    config_revision = config_revision + 1, model_checks = '{}'::jsonb,
    updated_at = NOW()
WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
"""
