"""Chameleon Cloud sites and the bare-metal node types new servers prefer."""

from typing import Final

#: The longest node type preference list a Chameleon server or policy may hold.
#: Blazar refuses a type it cannot reserve at once, so each costs one request.
MAX_CHAMELEON_NODE_TYPES: Final = 20

#: A node type, as Chameleon's reference API names them.
CHAMELEON_NODE_TYPE: Final = r"^[A-Za-z0-9_.-]{1,64}$"
#: The name of an OpenStack resource a lease uses: an image, flavor or network.
CHAMELEON_RESOURCE_NAME: Final = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"

#: Identity (Keystone v3) URLs of the bare-metal sites. An application
#: credential is made at one site and authenticates only there.
CHAMELEON_SITES: Final[tuple[tuple[str, str], ...]] = (
    ("CHI@TACC", "https://chi.tacc.chameleoncloud.org:5000/v3"),
    ("CHI@UC", "https://chi.uc.chameleoncloud.org:5000/v3"),
)

#: General-purpose x86 bare-metal types, strongest first, from Chameleon's
#: reference API (api.chameleoncloud.org/sites/{tacc,uc}/clusters/chameleon/
#: nodes.json, read 2026-12-13): logical CPUs, RAM, and nodes per site. Blazar
#: refuses a type with no node free for the whole lease at once, before it
#: stores anything, so the next type costs one request; a site without a type
#: refuses it the same way.
DEFAULT_CHAMELEON_NODE_TYPES: Final[tuple[str, ...]] = (
    "compute_zen3",  # 2x EPYC 7763; 256 threads; 256 GiB; TACC 32
    "compute_icelake_r650",  # 2x Xeon Platinum 8380; 160 threads; 256 GiB; TACC 52
    "compute_icelake_r750",  # 2x Xeon Platinum 8380; 160 threads; 256 GiB; TACC 20
    "compute_cascadelake_r",  # 2x Xeon Gold 6240R; 96 threads; 192 GiB; TACC 56, UC 42
    "compute_cascadelake",  # 2x Xeon Gold 6242; 64 threads; 192 GiB; TACC 24
    "compute_skylake",  # 2x Xeon Gold 6126; 48 threads; 192 GiB; TACC 32, UC 23
    "compute_haswell",  # 2x E5-2670 v3; 48 threads; 128 GiB; TACC 27
)

#: Defaults for a new server: Chameleon's supported Ubuntu image, its
#: bare-metal flavor, shared tenant network and public network, and its
#: images' login user.
DEFAULT_CHAMELEON_IMAGE: Final = "CC-Ubuntu24.04"
DEFAULT_CHAMELEON_FLAVOR: Final = "baremetal"
DEFAULT_CHAMELEON_NETWORK: Final = "sharednet1"
DEFAULT_CHAMELEON_PUBLIC_NETWORK: Final = "public"
DEFAULT_CHAMELEON_SSH_USER: Final = "cc"
#: Hours a new lease lasts. Chameleon allows at most seven days at once.
DEFAULT_CHAMELEON_DURATION: Final = 24
MAX_CHAMELEON_DURATION: Final = 168

#: Sandbox storage on a node the product creates. Every type above has one
#: disk, its root disk, with nothing mounted beside it (reference API, read
#: 2026-12-20), so the node's first-boot document binds this folder onto
#: itself on that disk, as a one-disk machine is prepared by hand.
CHAMELEON_SANDBOX_STORAGE_PATH: Final = "/srv/cloud-agent"
