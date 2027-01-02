Service Development Guide
=========================

This document outlines the process for adding new API services to the TrueNAS middleware, including
type annotations and API models. The ``update_`` plugin serves as the reference
implementation for these patterns.

Adding a New API Plugin
-----------------------

Plugin Directory Structure
^^^^^^^^^^^^^^^^^^^^^^^^^^

Create a new directory under ``src/middlewared/middlewared/plugins/`` (e.g., ``myservice/``):

.. code-block:: text

    plugins/myservice/
    ├── __init__.py      # Main service class definition
    ├── implementation.py # Implementation functions
    └── utils.py         # Helper utilities (optional)

The ``__init__.py`` file contains the service class and exports it via ``__all__``.

Service Class Definition
^^^^^^^^^^^^^^^^^^^^^^^^

Define your service class in ``__init__.py``:

.. code-block:: python

    from __future__ import annotations

    from middlewared.service import Service

    __all__ = ("MyServiceService",)


    class MyServiceService(Service):
        class Config:
            cli_namespace = 'system.myservice'
            role_prefix = 'MYSERVICE'

Registering the Service
^^^^^^^^^^^^^^^^^^^^^^^

Register your service in the ``ServiceContainer`` class located in
``src/middlewared/middlewared/service_container.py``:

.. code-block:: python

    from middlewared.plugins.myservice import MyServiceService

    class ServiceContainer(BaseServiceContainer):
        def __init__(self, middleware: "Middleware"):
            super(ServiceContainer, self).__init__(middleware)

            # ... existing services ...
            self.myservice = MyServiceService(middleware)

The attribute name (``self.myservice``) determines the service namespace in the API
(e.g., ``myservice.my_method``).

Adding Methods
--------------

To add a new API method to your service, follow these steps:

1. Define the API Models
^^^^^^^^^^^^^^^^^^^^^^^^

First, create the ``Args`` and ``Result`` classes in your API module (see `API Models`_):

.. code-block:: python

    @model
    class MyServiceMethodArgs:
        name: str = Field(description="Name parameter.")
        count: int = Field(default=10, description="Optional count with default value.")


    @model
    class MyServiceMethodResult:
        result: bool = Field(description="Whether the operation succeeded.")

Every field must have a description. A unit test checks this.

2. Import the Models
^^^^^^^^^^^^^^^^^^^^

In your service file, import the models from ``middlewared.api.current``:

.. code-block:: python

    from middlewared.api.current import (
        MyServiceMethodArgs, MyServiceMethodResult,
    )

3. Add the Method
^^^^^^^^^^^^^^^^^

Add the method to your service class with the ``@api_method`` decorator. The method should
delegate to an implementation function defined elsewhere in the package:

.. code-block:: python

    from .implementation import my_method as my_method_impl

    @api_method(
        MyServiceMethodArgs,
        MyServiceMethodResult,
        roles=['MYSERVICE_READ'],
        check_annotations=True,
    )
    async def my_method(self, name: str, count: int) -> bool:
        """
        Method docstring describes what it does.
        """
        return await my_method_impl(self.context, name, count)

The implementation function lives in a separate module (e.g., ``implementation.py``):

.. code-block:: python

    from middlewared.service import ServiceContext

    async def my_method_impl(context: ServiceContext, name: str, count: int) -> bool:
        # Actual implementation here
        return True

This pattern keeps service classes small and focused on API definitions while implementation
logic is organized in separate modules.

Requirements:

- The ``@api_method`` decorator takes the Args class, Result class, and options
- Set ``check_annotations=True`` to verify the API model matches the function signature and
  return type. This will be ``True`` by default in the future. All new methods must have this
  set; methods without it are legacy
- Method parameters must match the fields in the Args class
- Return type annotation must match the ``result`` field type in the Result class
- Add ``roles`` to specify required permissions (e.g., ``MYSERVICE_READ``, ``MYSERVICE_WRITE``)
- Service methods delegate to implementation functions, passing ``self.context`` and arguments

ServiceContext
""""""""""""""

The ``ServiceContext`` object provides access to middleware functionality within implementation
functions. It includes:

- ``context.middleware`` - Access to the middleware instance
- ``context.logger`` - Logger for the service
- ``context.s`` - Type-safe access to other services (and your own) via the service container
- ``context.call2()`` - Type-safe async call to other service methods
- ``context.call_sync2()`` - Type-safe synchronous call to other service methods

To call other services in a type-safe manner, use ``call2``/``call_sync2`` with ``context.s``:

.. code-block:: python

    from middlewared.service import ServiceContext

    async def my_method_impl(context: ServiceContext, name: str) -> dict:
        # Type-safe async call via context.s (service container)
        config = await context.call2(context.s.update.config)

        # Type-safe sync call with arguments
        result = context.call_sync2(context.s.zfs.resource.list_impl, query_params)

        return {'name': name, 'config': config}

The ``context.s`` attribute provides access to the service container with full type information.
Method references like ``context.s.update.config`` are validated at development time, ensuring
correct argument types and return values.

For calling legacy services not yet converted to the type-safe system:

.. code-block:: python

    # String-based calls for legacy services
    pool_config = await context.middleware.call('pool.query')
    system_info = context.middleware.call_sync('system.info')

Private Methods
^^^^^^^^^^^^^^^

Methods that are accessed by other services internally but not exposed publicly through the API
must use the ``@private`` decorator. Keep the number of public API methods as low as possible;
prefer private methods for internal service-to-service communication:

.. code-block:: python

    from .implementation import internal_helper as internal_helper_impl

    @private
    async def internal_helper(self, name: str) -> None:
        return await internal_helper_impl(self.context, name)

API Models
----------

Location
^^^^^^^^

Create API models in ``myservice.py`` in the directory of the current models. That is the one that
``src/middlewared/middlewared/api/current.py`` imports. Then import the file in the ``__init__.py`` of that directory.

A new plugin or method needs nothing else for clients of older API versions. They get "method not found". Changing a
method that was already released is different, see :doc:`/api/new_version`.

Basic Structure
^^^^^^^^^^^^^^^

.. code-block:: python

    from __future__ import annotations

    from typing import Literal

    from middlewared.api.base import Field, LongString, model

    __all__ = [
        "MyServiceMethodArgs", "MyServiceMethodResult",
    ]

Args and Result Classes
^^^^^^^^^^^^^^^^^^^^^^^

Every API method requires an ``Args`` class and a ``Result`` class:

.. code-block:: python

    @model
    class MyServiceMethodArgs:
        pass  # For methods with no arguments


    @model
    class MyServiceMethodResult:
        result: MyServiceEntry = Field(description="The service configuration.")

For methods with arguments:

.. code-block:: python

    @model
    class MyServiceDownloadArgs:
        url: str = Field(description="URL to download from.")
        timeout: int = Field(default=30, description="Timeout in seconds.")


    @model
    class MyServiceDownloadResult:
        result: bool = Field(description="Whether the download succeeded.")

Nested Models
^^^^^^^^^^^^^

For complex responses, create nested models:

.. code-block:: python

    @model
    class MyServiceStatusDetails:
        state: Literal['RUNNING', 'STOPPED', 'ERROR'] = Field(description="Current state.")
        message: str | None = Field(description="Status message.")


    @model
    class MyServiceStatus:
        code: Literal['OK', 'ERROR'] = Field(description="Status code.")
        details: MyServiceStatusDetails | None = Field(description="Detailed status information.")

Create and Update Models
^^^^^^^^^^^^^^^^^^^^^^^^

Make them from the entry. ``omit`` names the fields that a caller cannot send. With ``update=True`` every field is
optional, and a field that the caller did not send is ``undefined``:

.. code-block:: python

    @model(omit=("id", "state"))
    class MyServiceCreate(MyServiceEntry):
        pass


    @model(update=True)
    class MyServiceUpdate(MyServiceCreate):
        pass

Limits and Validators
^^^^^^^^^^^^^^^^^^^^^

Limits are arguments of ``Field``, or of ``Limits`` inside a type. Any function in ``Annotated`` is a validator. It gets
the value, and returns it or raises ``ValueError``:

.. code-block:: python

    def validate_even(value: int) -> int:
        if value % 2:
            raise ValueError("Must be even.")
        return value


    @model
    class MyServiceEntry:
        port: int = Field(ge=1, le=65535, description="TCP port.")
        workers: Annotated[int, validate_even] = Field(description="Number of workers.")
        names: list[Annotated[str, Limits(max_length=32)]] = Field(description="Names of the workers.")

A model can also have a ``prepare`` class method, which changes the data before it is checked, and a ``verify`` method,
which checks the finished object:

.. code-block:: python

    def verify(self) -> None:
        if self.minimum > self.maximum:
            raise ValueError("The minimum is higher than the maximum.")

Using Models
^^^^^^^^^^^^

Models are dataclasses. An object is always valid, no matter how it is made:

.. code-block:: python

    entry = validate(MyServiceEntry, row)       # from a dict, raises `ValidationErrors`
    options = MyServiceOptions(force=True)      # the same checks
    new = updated(entry, data)                  # a copy with every field that `data` has
    new = updated(new, state="ON")              # a copy with another value
    row = dump(new, secrets=True)               # a dict, without `secrets` they are hidden

Field Markers
^^^^^^^^^^^^^

A field's annotation may be wrapped in ``Secret``, ``Private`` or ``FullAdmin`` to change how middleware treats it:
redacted in results, hidden from API callers, or mutable only by a full administrator. Decide this for every new
field; :doc:`/api/field_markers` has the checklist and asks you to have Claude review the model.
