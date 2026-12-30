"""Postgres compute inventory and recoverable operations, one mixin per aggregate.

Every external result may be fenced against its worker lease, and every destructive decision
is rechecked in the transaction of its irreversible commit point.
"""

from __future__ import annotations

from cloud_agent.storage.repositories.compute.allocations import AllocationsMixin
from cloud_agent.storage.repositories.compute.autoscaling import AutoscalingMixin
from cloud_agent.storage.repositories.compute.connections import ConnectionsMixin
from cloud_agent.storage.repositories.compute.holds import HoldsMixin
from cloud_agent.storage.repositories.compute.move_out import MoveOutMixin
from cloud_agent.storage.repositories.compute.node_registration import NodeRegistrationMixin
from cloud_agent.storage.repositories.compute.operations import OperationsMixin
from cloud_agent.storage.repositories.compute.profiles import ProfilesMixin
from cloud_agent.storage.repositories.compute.retirement import RetirementMixin
from cloud_agent.storage.repositories.compute.rotation import RotationMixin


class PostgresComputeResourceRepository(
    ProfilesMixin,
    ConnectionsMixin,
    AllocationsMixin,
    OperationsMixin,
    AutoscalingMixin,
    NodeRegistrationMixin,
    HoldsMixin,
    MoveOutMixin,
    RotationMixin,
    RetirementMixin,
):
    """One durable identity for each resource instance and operation intent.

    Local state only: no provider calls and no plaintext credentials.
    """
