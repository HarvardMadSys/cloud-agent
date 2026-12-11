"""Shared preference order for general-purpose CloudLab nodes."""

from typing import Final

#: The longest node type preference list a server, an autoscaling or rotation
#: policy, or the CloudLab defaults may hold. A type CloudLab refuses costs one
#: experiment it fails within a minute before the next type is tried.
MAX_CLOUDLAB_NODE_TYPES: Final = 40

# Verified against https://docs.cloudlab.us/hardware.html,
# https://docs.emulab.net/hardware.html and
# https://www.cloudlab.us/portal-hardware.php. The first six (checked on
# 2026-10-12) are families from 2021 or later with at least 16 physical cores,
# 128 GiB RAM and more than 20 nodes: newer families first, then more CPU cores
# and RAM within the same introduction year. The rest (checked on 2026-11-28;
# c220g1, rs630 and rs620 on 2026-12-04) are fallbacks for when reservations
# hold every one of those: older or smaller x86 nodes, roughly strongest
# first. An acquisition submits the first type CloudLab has
# not refused yet; one whose free nodes other projects have reserved costs an
# experiment CloudLab fails within a minute, and the next type is tried. Keep
# this order independent of the changing number of currently free nodes.
DEFAULT_CLOUDLAB_NODE_TYPES: Final[tuple[str, ...]] = (
    "r6615",  # Clemson; 2025; 80 nodes; 32 cores; 192 GiB RAM
    "c6620",  # Utah; 2025; 132 nodes; 28 cores; 128 GiB RAM
    "r650",  # Clemson; 2022; 32 nodes; 72 cores; 256 GiB RAM
    "r6525",  # Clemson; 2022; 32 nodes; 64 cores; 256 GiB RAM
    "c6525-100g",  # Utah; 2021; 36 nodes; 24 cores; 128 GiB RAM
    "c6525-25g",  # Utah; 2021; 144 nodes; 16 cores; 128 GiB RAM
    "c6420",  # Clemson; 72 nodes; 32 cores; 384 GB RAM
    "c220g5",  # Wisconsin; 224 nodes; 20 cores; 192 GB RAM
    "d6515",  # Utah; 28 nodes; 32 cores; 128 GB RAM
    "c6320",  # Clemson; 84 nodes; 28 cores; 256 GB RAM
    "c220g2",  # Wisconsin; 163 nodes; 20 cores; 160 GB RAM
    "rs630",  # Mass; 38 nodes; 20 cores; 256 GB RAM
    "sm220u",  # Wisconsin; 10 nodes; 32 cores; 256 GB RAM
    "c8220",  # Clemson; 96 nodes; 20 cores; 256 GB RAM
    "rs620",  # Mass; 38 nodes; 16 or 20 cores; 128 to 384 GB RAM, most 256
    "c240g5",  # Wisconsin; 32 nodes; 20 cores; 192 GB RAM; one P100 GPU
    "sm110p",  # Wisconsin; 20 nodes; 16 cores; 128 GB RAM
    "d820",  # Emulab; 10 nodes; 32 cores; 128 GB RAM
    "c220g1",  # Wisconsin; 88 nodes; 16 cores; 128 GB RAM
    "xl170",  # Utah; 199 nodes; 10 cores; 64 GB RAM
    "d430",  # Emulab; 160 nodes; 16 cores; 64 GB RAM
    "c6220",  # APT; 64 nodes; 16 cores; 64 GB RAM
    "m510",  # Utah; 270 nodes; 8 cores; 64 GB RAM
)
