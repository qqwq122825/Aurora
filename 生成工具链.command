#!/bin/bash
set -eu
cd "$(dirname "$0")"
exec ./Aurora.command --make-toolchain
