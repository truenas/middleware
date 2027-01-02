API Versions
============

.. contents:: Table of Contents
    :depth: 3

Clients can connect to the API of an older release, for example ``/api/v27.1.0``. There is only one set of API models,
the current one. Calls from older clients are converted on the way in and on the way out.

.. code-block:: text

    api/
      __init__.py    CURRENT_VERSION
      current.py     imports the current models
      versions/      the schema of each released version, generated
      changes/       conversions between a version and the one before it
      aliases.py     releases that have the same API as an earlier one

The files in ``versions`` say which methods a release had, which fields they took and returned, and what the defaults
were. That is enough for most changes. None of these need any code:

* A new method. Older clients get "method not found".
* A new field with a default. Older clients do not see it, and their calls use the default.
* A field that was removed. It is dropped from calls of older clients.
* A field that has a new default. Older clients keep the old one.
* A method parameter that has a new name. Clients send parameters by position.

Changing the API
----------------

Change the current models. Write a converter if an older client would notice something that the list above does not
cover, for example a field that was renamed, has another type, or was required and is now gone.

Converters are functions in ``api/changes``, in the file of the version that **introduces** the change. They get a
``dict`` and return one:

.. code-block:: python

    # api/changes/v28_0_0.py

    def ports_update(value):
        # `port` became the list `ports`
        if "port" in value:
            value["ports"] = [value.pop("port")]
        return value


    def ports_entry(value):
        if "ports" in value:
            value["port"] = value.pop("ports")[0]
        return value


    upgrade = {"MyServiceUpdate": ports_update}
    downgrade = {"MyServiceEntry": ports_entry}

``upgrade`` converts parameters from the version before, and ``downgrade`` converts results to it. The key is the class
name of the model in the newer version. The package build fails if there is no such class.

* A converter runs after the defaults are filled in and before unknown fields are dropped, so it sees the old and the
  new fields.
* Check that a field is there before you use it. An update only has the fields that the client sent, and a query with
  ``select`` only has the fields that the client asked for.
* A converter applies to one class. Classes that inherit from it need their own entry.
* Secrets are already redacted in results for clients that may not see them.

.. important::
   Never edit a file in ``api/versions`` by hand. It says what a release did, not what it should have done.

Keeping the files up to date
----------------------------

GitHub checks the files, and a check that fails has the right file attached.

* **A stable or release branch** has the file of its own version. A pull request that changes the API there must include
  the new file. Porting the change to master brings the file along.
* **The 27 branches** do not have these files. When the API of ``stable/27`` changes, the next pull request on master that
  touches the API fails until it includes the new file. This is normally the one that ports the change.

The checks cannot tell whether older clients need a converter. Look at what changed in the file to decide that.

When a release branch is cut, for example ``release/28.0.0``:

1. Set ``CURRENT_VERSION`` in ``api/__init__.py`` on the stable branch to the next version, and add the file of that version
   to the stable branch and to master.
2. For a 27 release, add the line that the check asks for to ``.github/api_27_releases.txt`` on master.

If a release has the same API as an earlier one, add an alias instead of a file, see :doc:`aliases`.

The "Freeze API" workflow writes the file of any branch. ``middlewared --freeze-api`` writes the same file on a system that
runs the release.

Testing
-------

``tests/api2/test_legacy_api.py`` calls query and config methods with every version. To try one call yourself, connect
with that version:

.. code-block:: python

    from truenas_api_client import Client

    with Client("ws://localhost/api/v27.1.0") as c:
        c.call("auth.login_ex", {"mechanism": "PASSWORD_PLAIN", "username": "root", "password": "..."})
        print(c.call("myservice.config"))
