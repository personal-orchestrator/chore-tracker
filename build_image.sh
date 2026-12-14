#!/bin/bash
set -e

echo "Building local/chore-tracker:latest with podman..."
podman build -t local/chore-tracker:latest .

echo "Loading the image into the k3s containerd registry..."
podman save local/chore-tracker:latest | sudo k3s ctr images import -
echo "Done!"
