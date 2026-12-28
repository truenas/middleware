#!/bin/bash

if [ "$#" -eq 0 ]; then
  echo "Error: No arguments provided."
  exit 1
fi

discovery_nqn="nqn.2014-08.org.nvmexpress.discovery"
discovery_dev=$(echo "$@" | grep -oP '(?<=--device=)\w+')

if [[ $(</sys/class/nvme/${discovery_dev}/subsysnqn) != $discovery_nqn ]]; then
  echo "Error: Event not on discovery controller"
  exit 1
fi

queue="/var/run/${discovery_dev}-fabric-queue"
service="${discovery_dev}-of.service"

start_handler() {
  systemd-run --unit=$service /bin/bash -c "/usr/local/bin/nvmf-connect.sh $*"
}

echo "QUEUE" > $queue
start_handler "$@" && exit 0

# systemd-run also fails when the handler is already running. That is not an error, because the
# running handler reads the queue again before it exits and will process this event.
if [ "$(<$queue)" != "EXIT" ] && systemctl is-active --quiet $service; then
  exit 0
fi

# The handler is about to exit or has just exited, so it may have missed this event. Wait for a
# small interval and start it again.
sleep 0.1
start_handler "$@" && exit 0

echo "Error: $service failed to start, so this discovery change event was not processed" >&2
exit 1
