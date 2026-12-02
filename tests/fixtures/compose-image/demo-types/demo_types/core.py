"""The registration the workspace's build_core chains (``<package>.core.build_core``) and compose-api's runner does not
call, so check-compose-image.sh warns that compose-api lacks ``demo_ratio``."""


def build_core(core):
    core.register_type("demo_ratio", "float")
    return core
