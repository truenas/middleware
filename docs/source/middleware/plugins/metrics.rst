``metrics`` plugin: System metrics
==================================

.. contents:: Table of Contents
    :depth: 3

The ``truenas_metrics`` daemon records the metrics of the system in a SQLite database on the system dataset. The daemon
and the library that reads the database are in `truenas_pymetrics <https://github.com/truenas/truenas_pymetrics>`_. Its
``docs`` directory describes the collectors, the database and the exporters.

Middleware controls the daemon and gives its data to clients.

Control of the daemon
---------------------

On an HA system, the daemon runs only on the active controller. Its unit is not enabled, because middleware starts it.

* On a system without HA, ``ix-reporting.service`` calls ``reporting.start_service`` at boot.
* On an HA system, ``failover_/event.py`` starts the daemon on the controller that becomes active. It stops the daemon
  before it exports the pools.
* ``release_system_dataset`` in ``sysdataset.py`` stops the daemon while the system dataset is replaced.

The daemon reads ``/etc/truenas_metrics.json`` only when it starts. ``metrics.update``, each change of an enabled
exporter and each change of the server or the name of the UPS thus restart it.

``etc_files/truenas_metrics.py`` writes this file. After an error it removes the file, and the daemon does not start. An
old file can have lower limits, and the daemon would then delete history.

Queries
-------

A query keeps the database open on the system dataset. If the file is open during a failover, the export of the pool
fails and the controller reboots.

Code in middleware must open the database only with ``QueryGate.reader`` in ``plugins/metrics/gate.py``. A failover and
a move of the system dataset close the gate first. This stops the open queries and refuses new ones.

``metrics.live`` does not read the database, so it also works on the standby controller. It refuses the collectors whose
read can take a minute.

The ``reporting`` API
---------------------

The methods and events of ``reporting`` have no data of their own.

* ``plugins/reporting/translator.py`` calculates the graphs from the recorded metrics. ``GRAPHS`` has the collector and
  the fields of each graph.
* ``reporting.realtime`` has the values of ``plugins/metrics/system_stats.py``, which reads the kernel. Only the pool
  usage comes from the recorded metrics.
* ``reporting.config`` and ``reporting.exporters`` use the settings of ``metrics``.

All of ``reporting`` and the event ``container.metrics`` are deprecated and have ``removed_in = 'v29'``. Do not use them
in middleware. New clients use ``metrics.query`` and ``metrics.live``.

Adding a collector
------------------

Add the collector to ``truenas_pymetrics``. The ``metrics`` API then has it without a change in middleware.

If the collector needs a setting, give it to the daemon in ``etc_files/truenas_metrics.py`` and to ``metrics.live`` in
``live_options`` in ``plugins/metrics/sources.py``.

The database has the names of the entities from the last sample. If these can be wrong, give the current names in
``EntityNames`` in ``plugins/metrics/names.py``.

Adding an exporter type
-----------------------

1. Add the exporter to ``truenas_pymetrics``.
2. Add a model for its settings to ``api/<version>/metrics.py``, and make ``attributes`` accept it.
3. Return its settings from ``exporter_config`` in ``plugins/metrics/exporters.py``.

The settings are encrypted in the database.

Testing
-------

The API tests are in ``tests/api2``.

* ``test_metrics.py`` and ``test_metrics_exporters.py`` test the ``metrics`` API and the daemon.
* ``test_reporting_graphs.py``, ``test_reporting_realtime.py`` and ``test_reporting_settings.py`` test the ``reporting``
  API.
* ``test_530_ups.py`` tests the UPS service and the metrics of a UPS.
* ``test_system_dataset_move.py`` tests the move of the system dataset.

No test does a failover. After a change to the gate or to the control of the daemon, do a failover on an HA system while
queries run. The old controller must not reboot, and the history must be complete.
