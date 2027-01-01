"""Check that every converter in `api/changes` is for a type that exists. A typo would otherwise turn it off."""

from middlewared.api import CURRENT_VERSION
from middlewared.api.base import BaseModel
from middlewared.api.base.handler.frozen import changes, converter_name, frozen_versions, load
import middlewared.api.current  # noqa: F401


def subclasses(model: type[BaseModel]) -> set[str]:
    names = {model.__name__}
    for cls in model.__subclasses__():
        names |= subclasses(cls)
    return names


def type_names(version: str, side: str) -> set[str]:
    if version == CURRENT_VERSION:
        return subclasses(BaseModel)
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
