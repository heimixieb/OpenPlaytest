"""Resolve and instantiate optional OpenPlaytest plugins."""

from __future__ import annotations

import sys
from importlib import import_module, metadata
from inspect import Parameter, signature
from pathlib import Path
from typing import Any


def validate_plugin_spec(spec: str) -> str | None:
    if not isinstance(spec, str) or not spec.strip():
        return "Plugin spec must be a non-empty string"
    if ":" not in spec:
        return None
    module, _, attribute = spec.partition(":")
    if not all(part.isidentifier() for path in (module, attribute) for part in path.split(".")):
        return "Plugin spec must use module:attribute with valid dotted identifiers"
    return None


def resolve_plugin(
    spec: str,
    *,
    group: str | None = None,
    search_paths: list[str | Path] | tuple[str | Path, ...] | None = None,
) -> Any:
    """Resolve an import path or a named entry point in the given group."""
    error = validate_plugin_spec(spec)
    if error is not None:
        raise ValueError(error)
    if ":" in spec:
        for path in reversed(search_paths or ()):
            resolved = str(Path(path).resolve())
            if resolved not in sys.path:
                sys.path.insert(0, resolved)
        module, attribute = spec.split(":", 1)
        target: Any = import_module(module)
        for part in attribute.split("."):
            target = getattr(target, part)
        return target
    if group is None:
        raise ValueError(f"An entry point group is required for plugin {spec!r}")
    matches = [entry for entry in metadata.entry_points(group=group) if entry.name == spec]
    if len(matches) != 1:
        reason = "not found" if not matches else "ambiguous"
        raise ValueError(f"Plugin {spec!r} in entry point group {group!r} is {reason}")
    return matches[0].load()


def instantiate_plugin(
    spec: str, *, group: str, cfg: Any = None, full_config: Any = None, **extra: Any
) -> Any:
    """Call a plugin factory with the configuration and options it accepts."""
    runner_cwd = getattr(getattr(full_config, "runner", None), "cwd", None)
    target = resolve_plugin(spec, group=group, search_paths=[runner_cwd] if runner_cwd else None)
    factory_signature = signature(target)
    parameters = factory_signature.parameters
    keyword_names = {
        name for name, parameter in parameters.items()
        if parameter.kind in (Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY)
    }
    accepts_kwargs = any(p.kind == Parameter.VAR_KEYWORD for p in parameters.values())
    positional_names = [
        name for name, parameter in parameters.items()
        if parameter.kind in (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD)
    ]
    options = {**(getattr(cfg, "plugin_options", None) or {}), **extra}
    context = {"cfg": cfg, "full_config": full_config}
    for args in ((), (cfg,), (cfg, full_config)):
        occupied = set(positional_names[:len(args)])
        candidates = {
            **options,
            **{
                name: value
                for index, (name, value) in enumerate(context.items())
                if name in keyword_names or (accepts_kwargs and index >= len(args))
            },
        }
        kwargs = {
            name: value
            for name, value in candidates.items()
            if name not in occupied and (accepts_kwargs or name in keyword_names)
        }
        try:
            factory_signature.bind(*args, **kwargs)
        except TypeError:
            continue
        return target(*args, **kwargs)
    raise TypeError(f"Plugin {spec!r} has an unsupported factory signature {factory_signature}")
