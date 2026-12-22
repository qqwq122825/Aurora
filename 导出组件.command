#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
exec ./Aurora.command --export "$PWD/AuroraSceneKit"
