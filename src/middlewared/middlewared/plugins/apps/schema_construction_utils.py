import contextlib
from functools import partial, reduce
from operator import or_
import re
from typing import Annotated, Any, Callable, Literal, TypeAlias, TypedDict, Union, cast

from middlewared.api.base import Field, Limits, LongString, Multiline, NotRequired, dump, match_validator, validate
from middlewared.api.base.models import make_model
from middlewared.api.base.validation import check_items, check_model
from middlewared.service_exception import ValidationErrors
from middlewared.utils.filter_list import filter_list

from .schema_types import URI, AbsolutePath, Boolean, HostPath, Integer, IPvAnyAddress, String, length_check


class NotProvided:
    pass


CONTEXT_KEY_NAME = 'ix_context'
RESERVED_NAMES = [
    ('ix_certificates', dict),
    ('ix_certificate_authorities', dict),
    ('ix_volumes', dict),
    (CONTEXT_KEY_NAME, dict),
]
NOT_PROVIDED = NotProvided()
USER_VALUES: TypeAlias = dict[str, Any] | NotProvided


def _make_index_validator(item_models: list[type[Any]], model_name: str) -> Callable[[list[Any]], list[Any]]:
    """Check each item of a list with the model at the same index."""

    def _validate(value: list[Any]) -> list[Any]:
        if len(value) > len(item_models):
            raise ValueError(
                f'{model_name}: got {len(value)} items but only {len(item_models)} item models were generated'
            )

        items = zip(item_models, dump(value, secrets=True))
        result = check_items([(idx, item, partial(check_model, model)) for idx, (model, item) in enumerate(items)])
        return cast(list[Any], dump(result, secrets=True))

    return _validate


# Functionality we are concerned about which we would like to port over
#
# Make sure immutable types are only supported for basic types strings/booleans/integers/path
# Make sure we have tests for min/max/min_length/max_length

# Functionality to remove (these are not being used and we should remove them to reduce complexity)
# 1) Cron type
# 2) hostpathdirectory type
# 3) hostpathfile type
# 4) additional_attrs field attr is not being used
# 5) subquestions are being removed
# 6) show_subquestions_if are being removed
# 7) removing editable fields


def clean_list_item_error_paths(verrors: ValidationErrors) -> ValidationErrors:
    """
    Clean up validation error paths by removing intermediate list item model names.
    Only affects paths with list indices followed by model names containing '_ix_list_item_'.

    Examples:
    - "servers.0.app_create_servers_ix_list_item_0.name" -> "servers.0.name"
    - "nested.0.items.1.app_create_ix_list_item_2.value" -> "nested.0.items.1.value"
    - "database.config.host" -> "database.config.host" (unchanged - no list index)
    """
    cleaned_errors = ValidationErrors()
    seen_errors = set()  # Track (path, message) to avoid duplicates

    for error in verrors.errors:
        # Clean the error path
        cleaned_path = clean_single_error_path(error.attribute)

        # Create a key for deduplication
        error_key = (cleaned_path, error.errmsg, error.errno)

        # Only add if we haven't seen this exact error before
        if error_key not in seen_errors:
            seen_errors.add(error_key)
            cleaned_errors.add(cleaned_path, error.errmsg, error.errno)

    return cleaned_errors


def clean_single_error_path(path: str) -> str:
    """
    Remove list item model names from a single error path.

    Only removes segments that:
    1. Follow a numeric index (indicating a list position)
    2. Contain the '_ix_list_item_' marker

    Examples:
    - "servers.0.app_create_servers_ix_list_item_0.name" -> "servers.0.name"
    - "data.0.items.1.app_create_ix_list_item_2.value" -> "data.0.items.1.value"
    """
    # Pattern matches: .digit.anything_ix_list_item_anything
    # Captures only the .digit part and removes the model name
    # This handles all occurrences including nested lists in a single pass
    pattern = r'(\.\d+)\.[^.]*_ix_list_item_[^.]*'

    # Replace all occurrences at once - no loop needed
    cleaned_path = re.sub(pattern, r'\1', path)

    return cleaned_path


class ConstructSchemaResult(TypedDict):
    verrors: ValidationErrors
    new_values: dict[str, Any]
    schema_name: str


def construct_schema(
    item_version_details: dict[str, Any], new_values: dict[str, Any], update: bool,
    old_values: USER_VALUES = NOT_PROVIDED,
) -> ConstructSchemaResult:
    schema_name = f'app_{"update" if update else "create"}'
    model = generate_model(item_version_details['schema']['questions'], schema_name, new_values, old_values)
    verrors = ValidationErrors()
    try:
        # This also adds the defaults of the fields that the user did not provide
        new_values = dump(validate(model, new_values))
    except ValidationErrors as e:
        # Clean up list item model names from error paths
        cleaned_errors = clean_list_item_error_paths(e)
        # Don't add 'values' prefix - just extend the errors directly
        verrors.extend(cleaned_errors)

    return {
        'verrors': verrors,
        'new_values': new_values,
        'schema_name': schema_name,
    }


def generate_model(
    dict_attrs: list[dict[str, Any]], model_name: str, new_values: USER_VALUES = NOT_PROVIDED,
    old_values: USER_VALUES = NOT_PROVIDED, parent_hidden: bool = False,
) -> type[Any]:
    """
    Generate a model from a list of dictionary attributes.
    """
    fields: dict[str, Any] = {}
    nested_models: dict[str, Any] = {}
    show_if_attrs: dict[str, Any] = {}
    eval_context = show_if_context(dict_attrs, new_values)

    for attr in dict_attrs:
        var_name = attr['variable']
        schema_def = attr['schema']
        attr_value = new_values.get(var_name, NOT_PROVIDED) if isinstance(new_values, dict) else NOT_PROVIDED
        old_attr_value = old_values.get(var_name, NOT_PROVIDED) if isinstance(old_values, dict) else NOT_PROVIDED

        field_hidden = parent_hidden or hidden_by_show_if(schema_def, eval_context)

        field_type, field_info, nested_model = process_schema_field(
            schema_def, f'{model_name}_{var_name}', attr_value, old_attr_value,
            field_hidden=field_hidden,
        )
        if nested_model:
            nested_models[var_name] = nested_model
        if schema_def.get('show_if'):
            show_if_attrs[var_name] = schema_def['show_if']
        fields[var_name] = (field_type, field_info)

    # Create the model dynamically
    model = make_question_model(model_name, fields)

    if show_if_attrs and not parent_hidden:
        # What we want to do here is make sure that we are not injecting default values
        # for fields which have conditional defaults set
        provided_values = new_values if isinstance(new_values, dict) else {}
        defaults = get_defaults(model, provided_values)
        rebuild = False
        # If we were not able to get defaults, no need to do the below magic
        # It just means that a validation error occurred and we are going to raise it anyways
        # Also if a user already has provided value for some attr which has show_if set, there is
        # no need to mark that field as NotRequired etc
        candidate_attrs: list[str] = (
            [] if defaults is None else [k for k in show_if_attrs if k not in provided_values]
        )
        for attr_name in candidate_attrs:
            assert defaults is not None
            if not filter_list([defaults], show_if_attrs[attr_name]):
                # This means we should not be injecting default values here and instead mark it as NotRequired
                fields[attr_name][1].pop('default_factory', None)
                fields[attr_name][1]['default'] = NotRequired
                rebuild = True

        if rebuild:
            model = make_question_model(model_name, fields)

    return model


def make_question_model(name: str, fields: dict[str, tuple[Any, dict[str, Any]]]) -> type[Any]:
    """:param fields: the type and the `Field` arguments of each question"""
    # A question can have any name, also one that is not valid in Python or that means something to a model
    return cast(
        type[Any],
        make_model(
            name,
            __name__,
            {
                f'field_{i}': (type_, Field(api_name=variable, **kwargs))
                for i, (variable, (type_, kwargs)) in enumerate(fields.items())
            },
            unknown="keep",
        ),
    )


def show_if_context(dict_attrs: list[dict[str, Any]], values: USER_VALUES) -> dict[str, Any]:
    """Return the values that a `show_if` of a question in `dict_attrs` reads.
    A question with no value in `values` contributes its schema default."""
    eval_context: dict[str, Any] = {}
    if isinstance(values, dict):
        eval_context.update(values)
    for attr in dict_attrs:
        if attr['variable'] not in eval_context and 'default' in attr['schema']:
            eval_context[attr['variable']] = attr['schema']['default']
    return eval_context


def hidden_by_show_if(schema_def: dict[str, Any], eval_context: dict[str, Any]) -> bool:
    """Return whether the `show_if` of `schema_def` hides the question for `eval_context`.
    An empty `eval_context` hides nothing.
    A `show_if` that reads a variable that `eval_context` lacks hides the question."""
    show_if = schema_def.get('show_if')
    return bool(show_if and eval_context and not filter_list([eval_context], show_if))


def get_defaults(model: type[Any], new_values: dict[str, Any]) -> dict[str, Any] | None:
    # We will try to get default values form the current model being passed by dumping values
    # if we are not able to do that, it is fine - it just probably means that we had
    # required fields and they were not found, in this case we will be raising a validation
    # error to the user anyways
    with contextlib.suppress(ValidationErrors):
        return cast(dict[str, Any], dump(validate(model, new_values), secrets=True))
    return None


def process_schema_field(
    schema_def: dict[str, Any], model_name: str, new_values: USER_VALUES, old_values: USER_VALUES,
    field_hidden: bool = False,
) -> tuple[Any, dict[str, Any], type[Any] | None]:
    """
    Process a schema field type / `Field` arguments and any nested model if applicable which was generated.
    """
    schema_type = schema_def['type']
    field_type: Any = None
    nested_model: type[Any] | None = None
    field_info = create_field_info_from_schema(schema_def, field_hidden=field_hidden)
    match schema_type:
        case 'int':
            field_type = Integer
        case 'string' | 'text':
            field_type = String if schema_type == 'string' else Multiline[LongString]
            # We can probably have more complex logic here for string types
        case 'boolean':
            field_type = Boolean
        case 'ipaddr':
            field_type = IPvAnyAddress
        case 'uri':
            field_type = URI
        case 'hostpath':
            field_type = Annotated[HostPath, length_check(schema_def.get('min_length'), schema_def.get('max_length'))]
        case 'path':
            field_type = Annotated[
                AbsolutePath, length_check(schema_def.get('min_length'), schema_def.get('max_length'))
            ]
        case 'dict':
            if dict_attrs := schema_def.get('attrs', []):
                # Pass field_hidden to nested model generation
                field_type = nested_model = generate_model(
                    dict_attrs, model_name, new_values, old_values, parent_hidden=field_hidden
                )
                if not field_hidden:
                    field_info.pop('default', None)
                    field_info['default_factory'] = partial(check_model, nested_model, {})
            else:
                # We have a generic dict type without specific attributes
                field_type = dict
        case 'list':
            annotated_items = []
            if list_items := schema_def.get('items', []):
                # Get the single item schema (we assume only 1 or 0 items)
                item_schema = list_items[0]['schema']

                # Get actual list values for model generation
                actual_list_values: list[Any] = []
                if isinstance(new_values, list):
                    actual_list_values = new_values
                elif 'default' in schema_def and isinstance(schema_def['default'], list):
                    actual_list_values = schema_def['default']

                # Generate models based on actual values if we have them and it's a dict type
                if actual_list_values and item_schema['type'] == 'dict' and 'attrs' in item_schema:
                    item_models = []

                    # Generate one model per list item
                    # This avoids discriminator conflicts when items have the same discriminator value
                    # but different nested configurations (e.g., different acl_enable values)
                    for idx, item_value in enumerate(actual_list_values):
                        # Generate model with actual values for proper show_if evaluation
                        # This ensures nested show_if conditions work correctly
                        item_model = generate_model(
                            item_schema['attrs'],
                            f"{model_name}_ix_list_item_{idx}",
                            item_value if isinstance(item_value, dict) else {},
                            NOT_PROVIDED,  # No old values for list items
                            parent_hidden=field_hidden
                        )
                        item_models.append(item_model)

                    # Use validator approach instead of Union
                    if item_models:
                        # Use validator approach to avoid Union validation bugs
                        validator = _make_index_validator(item_models, model_name)
                        field_type = Annotated[list[Any], validator]
                    else:
                        # No models generated, fall back to regular processing
                        for item in list_items:
                            item_type, item_info, _ = process_schema_field(
                                item['schema'], f'{model_name}_{item["variable"]}', NOT_PROVIDED, NOT_PROVIDED,
                                field_hidden=field_hidden
                            )
                            annotated_items.append(Annotated[item_type, limits(item_info)])
                        if annotated_items:
                            union_type: Any = reduce(or_, annotated_items)
                            field_type = list[union_type]
                        else:
                            field_type = list
                else:
                    # No actual values or non-dict items - fallback to existing behavior
                    # Process items without old values (immutability not supported in lists)
                    for item in list_items:
                        item_type, item_info, _ = process_schema_field(
                            item['schema'], f'{model_name}_{item["variable"]}', NOT_PROVIDED, NOT_PROVIDED,
                            field_hidden=field_hidden
                        )
                        annotated_items.append(Annotated[item_type, limits(item_info)])
                    union_type_2: Any = reduce(or_, annotated_items)
                    field_type = list[union_type_2]
            else:
                # We have a generic list type without specific items
                field_type = list
        case _:
            raise ValueError(f'Unsupported schema type: {schema_type!r}')

    assert field_type is not None

    if schema_def.get('null', False):
        field_type = Union[field_type, None]

    if schema_def.get('immutable') and schema_type in (
        'string', 'int', 'boolean', 'path'
    ) and old_values is not NOT_PROVIDED:
        # If we have a value for this field in old_values, we should not allow it to be changed
        field_type = Literal[old_values]
    elif schema_def.get('enum') and schema_type in ('boolean', 'string'):
        enum_values = [v['value'] for v in schema_def['enum']]
        if enum_values:  # Only create Literal if there are actual enum values
            field_type = Literal[*enum_values]

    if schema_def.get('valid_chars'):
        # If valid_chars is specified, we can use a match_validator to ensure the value matches the regex
        field_type = Annotated[field_type, match_validator(re.compile(schema_def['valid_chars']))]

    return field_type, field_info, nested_model


def create_field_info_from_schema(schema_def: dict[str, Any], field_hidden: bool = False) -> dict[str, Any]:
    """
    Create the `Field` arguments from schema definition.
    """
    field_kwargs: dict[str, Any] = {}

    # If field is hidden by parent's show_if, make it NotRequired
    if field_hidden:
        field_kwargs['default'] = NotRequired
    elif 'default' in schema_def:
        field_kwargs['default'] = schema_def['default']
    elif not schema_def.get('required', False):
        # If a field is not marked as required, we set default to NotRequired
        # which means that it is fine if this field is not set/specified and will
        # not be added to normalized data
        # lists/dicts are special in our old implementation as they always have their
        # defaults populated if none are set
        if schema_def['type'] == 'list':
            field_kwargs['default_factory'] = list
        elif schema_def['type'] == 'dict':
            field_kwargs['default_factory'] = dict
        else:
            field_kwargs['default'] = NotRequired

    # Add validation constraints
    if schema_def['type'] == 'list':
        # For lists, min/max refer to the number of items
        if 'min' in schema_def:
            field_kwargs['min_length'] = schema_def['min']
        if 'max' in schema_def:
            field_kwargs['max_length'] = schema_def['max']
    elif schema_def['type'] in ('string', 'text', 'path'):
        # For string types, use min_length/max_length
        # Skip hostpath if it has length constraints (handled in type)
        if 'min_length' in schema_def:
            field_kwargs['min_length'] = schema_def['min_length']
        if 'max_length' in schema_def:
            field_kwargs['max_length'] = schema_def['max_length']
    else:
        # For numeric types (int), min/max are bounds
        if 'min' in schema_def:
            field_kwargs['ge'] = schema_def['min']
        if 'max' in schema_def:
            field_kwargs['le'] = schema_def['max']

    return field_kwargs


def limits(field_kwargs: dict[str, Any]) -> Limits:
    return Limits(**{key: value for key, value in field_kwargs.items() if key in Limits.__dataclass_fields__})
