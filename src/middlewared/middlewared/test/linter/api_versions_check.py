"""Check that every converter in `api/changes` is for a type that exists. A typo would otherwise turn it off."""


from middlewared.api import CURRENT_VERSION
from middlewared.api.base import is_model
from middlewared.api.base.handler.frozen import changes, converter_name, frozen_versions, load
import middlewared.api.current


def model_names() -> set[str]:
    """Every model of the current version, also those that are only a field of another one."""
    return {name for name, value in vars(middlewared.api.current).items() if is_model(value)}


def type_names(version: str, side: str) -> set[str]:
    if version == CURRENT_VERSION:
        return model_names()
    frozen = load(version)
    schemas = [*frozen[side].defs.values(), *(method[side] for method in frozen["methods"].values())]
    return {converter_name(schema) for schema in schemas}


def main() -> None:
    errors = []
    for version in [*frozen_versions(), CURRENT_VERSION]:
        for side, converters in zip(("accepts", "returns"), changes(version)):
            unknown = sorted(converters.keys() - type_names(version, side))
            errors += [f"api/changes for {version}: there is no type {name!r} in {side}" for name in unknown]
    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    main()
