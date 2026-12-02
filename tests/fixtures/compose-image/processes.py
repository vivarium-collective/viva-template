"""A workspace process for viva-template's compose image check (.github/workflows/compose-image-ci.yml).

Its name is its own: a class named like one of process-bigraph's (Grow, for one) is shadowed by it in a workspace's
build_core(), and the check would then run process-bigraph's class instead of this one.
"""

from process_bigraph import Process


class DemoGrowth(Process):
    """level <- level * rate each step."""

    config_schema = {"rate": {"_type": "float", "_default": 2.0}}

    def inputs(self):
        return {"level": "float"}

    def outputs(self):
        return {"level": "float"}

    def update(self, state, interval=1.0):
        return {"level": state["level"] * (self.config["rate"] - 1.0)}
