# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository Overview

This is the TrueNAS middleware repository, which contains the core daemon that powers the TrueNAS storage operating system. The middleware is an async Python-based WebSocket API server with a distributed plugin architecture.

## Build and Development Commands

### Building and Installing Middleware

```bash
# Full rebuild, install, and service restart (run from src/middlewared/)
make reinstall

# Individual steps:
make stop_service      # Stop the middlewared service
make build_deb         # Build Debian package
make install           # Install built package
make migrate           # Run database migrations
make start_service     # Restart middlewared service

# For container builds (no systemd)
make reinstall_container
```

### Running Tests

**Integration/API Tests** (requires connection to TrueNAS instance):
```bash
# Run all API tests
./tests/runtest.py --ip <IP> --password <PASSWORD> --interface <INTERFACE>

# Run specific test directory
./tests/runtest.py --ip <IP> --password <PASSWORD> --interface <INTERFACE> --test_dir api2
./tests/runtest.py --ip <IP> --password <PASSWORD> --interface <INTERFACE> --test_dir sharing_protocols
./tests/runtest.py --ip <IP> --password <PASSWORD> --interface <INTERFACE> --test_dir sharing_protocols/s3

# Run specific test file
./tests/runtest.py --ip <IP> --password <PASSWORD> --interface <INTERFACE> --test test_smb.py

# Run multiple specific tests
./tests/runtest.py --ip <IP> --password <PASSWORD> --interface <INTERFACE> --tests test_lock.py,test_mail.py
```

**Unit Tests**:
```bash
python3 tests/run_unit_tests.py
```

**Development Mode** (live debugging with console output):
```bash
systemctl stop middlewared
middlewared --log-handler=console --debug-level DEBUG
```

### Test Dependencies

Install test dependencies on Debian-based systems:
```bash
apt install python3-pip samba smbclient sshpass snmp libiscsi-dev
cd tests && pip3 install -r requirements.txt
```

## Architecture Overview

### Core Components

**Middleware Daemon** (`src/middlewared/middlewared/main.py`):
- Main entry point is the `Middleware` class
- Async Python application built on aiohttp for WebSocket API
- Manages plugin loading, service lifecycle, and job queuing
- Handles API versioning and method routing

**Plugin System** (`src/middlewared/middlewared/plugins/`):
- 70+ plugin modules organized as either:
  - Single-file plugins: `account.py`, `smb.py`, `nfs.py`, etc.
  - Multi-directory plugins: `account_/`, `smb_/`, `nfs_/`, etc. (for complex functionality)
- Each plugin exports one or more Service classes
- Services are automatically discovered and registered by the middleware daemon

**Service Types**:
- `Service`: Base service class for general functionality
- `ConfigService`: Configuration-only operations (no CRUD)
- `CRUDService`: Full Create/Read/Update/Delete with datastore integration
- `CompoundService`: Combines multiple implementations for same namespace
- `SharingService`: Base for file sharing protocols (SMB, NFS, iSCSI, etc.)
- `SystemServiceService`: For system-wide daemon management

### API Method Declaration

Methods are declared with the `@api_method` decorator:

```python
@api_method(
    InputArgsType,      # model of the arguments
    OutputReturnType,   # model of the return value
    roles=['ROLE_NAME'],  # Required RBAC roles
    audit='Action description',  # Audit logging
    pass_app=True,      # Optional: inject app context
)
async def do_create(self, app, data):
    # Implementation
    pass
```

**API Models** (full guide: `docs/source/middleware/service.rst`):
- Models are dataclasses made with `@model` from `middlewared.api.base`. Use `@model(update=True)` when every field is optional and `@model(omit=("id",))` to leave out fields of the parent. A field without a value is `undefined`.
- `validate(Model, data)` makes an object from a dict or raises `ValidationErrors`. `dump(obj)` makes a dict with the secrets hidden, `dump(obj, secrets=True)` shows them. `updated(old, data)` merges an update, `updated(old, name=value)` changes fields. Calling a model runs the same checks as `validate`.
- Limits go in `Field(ge=1, max_length=32)`, or in `Annotated[str, Limits(max_length=32)]` for a list item or a shared type. Any function in `Annotated` is a validator.

**API Model Field Descriptions**:
- Every field in API models (`Args`, `Result`, `Entry` classes) **must** have a description via `Field(description=...)`.
- This is enforced by `test_api_docstrings` in the unit test suite.
- Description can be formatted with Markdown.

**API Model Field Markers** (full guide: `docs/source/api/field_markers.rst`):
- For every field you add or change in a public API model, decide whether its annotation needs a marker from `middlewared.api.base`, and state the decision for each new field when you report the change. Trace where the value ends up (command line, configuration file, database, result) before deciding.
- `Secret[T]`: passwords, keys, tokens, passphrases. Must wrap the whole field (`Secret[str | None]`, never `Secret[str] | None`). The attribute is the plain value, so never log it; `dump(obj)` and `repr(obj)` hide it, `dump(obj, secrets=True)` does not.
- `Private[T]`: a field only middleware may set. It is dropped from the published schema and a caller who supplies it gets the same error as an unknown key.
- `FullAdmin[T]`: a value passed unvalidated to a root command line, a privileged daemon's configuration file, or the kernel command line ("extra options", "additional arguments", "auxiliary parameters"). Only `FULL_ADMIN` may set or change it; the field stays in the schema. Enforced by `CRUDService.create`/`update` and `ConfigService.update`; a method that accepts such a payload outside those wrappers must call `check_full_admin_model`, and `test_full_admin_fields_are_enforced` fails otherwise.
- `Multiline[T]`: a string that may carry a line break. Every string of an API model rejects `\n` and `\r` by default, wherever it sits within it (list item, dict key or value, union member, nested model). The default is a ban because a value interpolated bare into a line-oriented configuration file lets its caller append directives. Mark a PEM body, an aux-config block, a banner, a script, text built from an exception, and anything read back from a kernel, a filesystem, a catalog or a remote server. Do not mark a name, an identifier, a path or a hostname. An entry model has to read back whatever is stored, so mark it where the value also arrives from outside the API, or lives somewhere the scrub migration cannot reach (an encrypted column holds ciphertext).
- When the whole endpoint is the capability (tunables), gate the case in the plugin with `app_needs_full_admin_check` instead of marking a field.

**Method Docstrings**:
- Every public API method (decorated with `@api_method`) **must** have a docstring.
- The docstring is a description of the method, formatted with reStructuredText (RST).
- Do **not** use Google- or NumPy-style docstrings (no `Args:`/`Returns:`/`Parameters` sections).
- Do **not** document parameters or return values in the method docstring; those descriptions belong only in the API models (see **API Model Field Descriptions** above).
- Every mention of another API method (or the method itself) **must** be a method reference, e.g. ``:method:`core.bulk` ``. The docs preprocessor expands this to the full ``:doc:`core.bulk <api_methods_core.bulk>` `` cross-reference at build time.
- If the description includes example code, it **must** be JSON-RPC (as passed by the API client), not Python.
- Admonitions, when used, **must** be one of these four RST directives, chosen by severity:
  - `.. warning::` — risk of fatal errors, data loss, hardware damage, service disruption, or liability if the caller is not careful (e.g. a destructive rollback).
  - `.. important::` — information that does not quite merit a warning but deserves more attention than a note.
  - `.. note::` — generic contextual or additional information, requirements, or technical limitations (including soft consequences of not following a recommendation).
  - `.. tip::` — a recommendation or best practice that improves the result or experience.
  - Do **not** overuse admonitions — most docstrings need none. Reserve them for information that genuinely stands apart from the surrounding prose.

**API Versioning** (full guide: `docs/source/api/new_version.rst`):
- There is one set of API models, the current one. Older versions are served from generated files in `src/middlewared/middlewared/api/versions/`. Never edit those by hand.
- When a change to a released method cannot be expressed by a schema (a renamed field, another type, a required field that is gone), add a function to `src/middlewared/middlewared/api/changes/` in the file of the version that introduces it.
- API modules (`src/middlewared/middlewared/api/`) must not import anything from `middlewared.plugins`. Define the constants, types and validators that API models need in the API package. Put shared, version-independent definitions in `src/middlewared/middlewared/api/base/types/`.

### Data Persistence

**Database System**:
- SQLite-based with SQLAlchemy ORM
- Models inherit from `middlewared.sqlalchemy.Model`
- Database migrations managed via Alembic (`src/middlewared/middlewared/alembic/`)
- Custom column types: `EncryptedText`, `JSON`, `MultiSelectField`, `DateTime`, `Time`

**Datastore Access**:
- Via `self.middleware.call('datastore.query', 'table', filters, options)`
- CRUD: `datastore.create()`, `datastore.update()`, `datastore.delete()`
- Supports filtering and complex queries

### Job System

**Async Job Execution** (`middlewared/job.py`):
- Methods decorated with `@job` become async background jobs
- Job states: WAITING, RUNNING, SUCCESS, FAILED, ABORTED
- Job logs stored in `/var/log/jobs/`
- Progress callback support for long-running operations

**Calling Other Services**:
```python
# From within a service:
result = await self.middleware.call('service.method', arg1, arg2)

# Calling with job support:
job_id = await self.middleware.call('service.long_running_method', arg1)
```

### Authorization & Authentication

**RBAC System** (`middlewared/role.py`):
- 50+ role types for granular access control
- Role prefixes: `READONLY_ADMIN`, `SHARING_*`, `SERVICE_*`, `ACCOUNT_*`, etc.
- Each API method specifies required roles
- Session-based authentication via WebSocket

**Common Patterns**:
- Services log via `self.logger` (automatically provided)
- Error handling via `CallError` and `ValidationError` exceptions
- Database queries abstracted through datastore service
- All I/O operations should be async (`async def`, `await`)

## Key Directories

| Directory | Purpose |
|-----------|---------|
| `src/middlewared/middlewared/` | Main middleware package |
| `src/middlewared/middlewared/plugins/` | Service plugins (core business logic) |
| `src/middlewared/middlewared/api/` | API versioning and type definitions |
| `src/middlewared/middlewared/service/` | Service base classes and decorators |
| `src/middlewared/middlewared/utils/` | Shared utilities |
| `src/middlewared/middlewared/alert/` | Alert/notification system |
| `src/middlewared/middlewared/etc_files/` | Config file templates (Mako and Python scripts) |
| `src/middlewared/middlewared/alembic/` | Database migrations |
| `tests/` | Integration and API test suites |
| `tests/api2/` | Main API tests (200+ tests) |
| `tests/sharing_protocols/` | SMB, NFS, iSCSI, Fibre Channel, NVMe-oF, S3 tests |
| `tests/directory_services/` | AD, LDAP, FreeIPA, SSH tests |
| `tests/unit/` | Internal middleware unit tests |

## Development Workflow

### Adding a New API Endpoint

1. **Create or modify a service plugin** in `src/middlewared/middlewared/plugins/`
2. **Define input/output models** with `@model` in `src/middlewared/middlewared/api/`
3. **Add the method** with `@api_method` decorator and appropriate roles
4. **Implement the logic** using async/await
5. **Rebuild and install**: `make -C src/middlewared reinstall`
6. **Test the endpoint** using WebSocket API or integration tests

### Making Database Schema Changes

1. **Update the model** in the service plugin
2. **Create an Alembic migration**: `alembic revision -m "description"`
3. **Edit the migration** in `src/middlewared/middlewared/alembic/versions/`
4. **Run migration**: `make -C src/middlewared migrate`

### Writing Integration Tests

Tests use pytest and WebSocket client from `middlewared.test.integration.utils`:

```python
from middlewared.test.integration.utils import call, ssh

def test_example():
    # Call API method
    result = call('service.method', arg1, arg2)

    # Execute SSH command on test system
    output = ssh('ls -la /mnt/pool')

    # Assert results
    assert result['status'] == 'SUCCESS'
```

Common test patterns:
- Use `@pytest.fixture(scope="module")` for test setup/teardown
- Use `call()` for API method invocation
- Use `ssh()` for direct command execution on test system
- Use context managers for resource cleanup

## Python Standards

- **Python 3.11+** required
- Use modern type hints: `dict`, `list`, `set` instead of `typing.Dict`, `typing.List`, `typing.Set` (PEP-585)
- Do not use `select.select`; use `poll` instead
- Do not use `os.listdir`; ruff bans it. Use `os.scandir` instead:
  - Put the loop inside `with os.scandir(path) as entries:` and iterate `entries` directly.
  - Do not collect entries into a list (`list(entries)`, `[entry.name for entry in entries]`).
  - Build a full set only for set math, such as live keys against desired keys.
- All async code should use proper `async`/`await` patterns
- Follow existing code style in the repository
- **Atomic file writes**: Use `atomic_write` from `middlewared.utils.io` when writing system config files, security-sensitive files (SSH keys, credentials), or files that other processes may be reading concurrently. It provides atomic replacement with symlink race protection. Use standard `open()` for regular application data, logs, or temporary files.

## Logging Guidelines

Log **problems and state changes, not routine success** — absence of error messages means things worked. Use `self.logger`.

**Levels:**
- **ERROR** — operation failures, unexpected exceptions (always `exc_info=True`), service state problems, data inconsistencies.
- **WARNING** — recoverable/degraded conditions, non-critical config issues, failed non-critical cleanup, unexpected-but-handled data.
- **INFO** — significant state changes and milestones (pool imports, service starts, setup completion).
- **DEBUG** — flow through complex multi-step operations, significant code-path entry/exit, race-condition workarounds.

**Do NOT log:** routine reads/queries/`get_instance`, datastore lookups and config retrieval, successful routine CRUD, internal helper calls, data transforms, cache hits, or anything sensitive (credentials, keys, passwords). For input validation raise `ValidationError`; for permission/operational failures raise `CallError` — don't log instead of raising.

**Conventions:**
- Include a resource identifier in every message; use the `'resource: description'` format.
- Pass `exc_info=True` on all exception logs to capture the stack trace.
- Log an error once — don't re-log the same failure at multiple levels as it propagates.

```python
except Exception:
    self.logger.error('%s: failed to perform operation', resource_name, exc_info=True)
    raise
```

## Important Notes

- **Service Access**: Always call other services via `self.middleware.call('service.method', ...)`, never import and instantiate directly.
- **Database Access**: Use the datastore service abstraction, not direct SQL queries.
- **Error Handling**: Use `CallError` for operational/runtime failures (system state, resource busy, I/O errors). Use `ValidationError` only when the **caller's input** is the problem (invalid argument value, nonexistent entity referenced by an argument, incompatible options). If the input is valid but the system can't perform the operation, that's a `CallError`, not a `ValidationError`.
- **Logging**: Use `self.logger` in services for consistent logging (see Logging Guidelines above).
