"""Compose catalog definitions and environment settings for test scenarios."""

from copy import deepcopy

import yaml


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def compose_config(base: str, additions: str) -> str:
    """Apply shared execution settings and select supplied resources in each environment."""
    config = yaml.safe_load(base)
    settings = yaml.safe_load(additions) or {}
    station = settings.pop("workstation", None)
    if station is not None:
        image = {key: value for key, value in station.items() if key not in ("setup", "cache")}
        if image:
            config.setdefault("workstations", {})["default"] = image
        for environment in config["environments"].values():
            if image:
                environment["workstation"] = "default"
            for key in ("setup", "cache"):
                if key in station:
                    environment[key] = deepcopy(station[key])
    for key in ("env", "resources", "network"):
        if key in settings:
            value = settings.pop(key)
            for environment in config["environments"].values():
                environment[key] = deepcopy(value)
    for key in ("repositories", "services"):
        if key in settings:
            names = [repo["name"] for repo in settings[key]] if key == "repositories" else list(settings[key])
            for environment in config["environments"].values():
                environment[key] = names.copy()
    config.update(settings)
    return yaml.dump(config, Dumper=_Dumper, sort_keys=False)
