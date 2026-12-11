# Point this repository at .githooks (local only, reversible).
$ErrorActionPreference = "Stop"
$repo = Split-Path $PSScriptRoot -Parent
git -C $repo config core.hooksPath .githooks
Write-Host "core.hooksPath=.githooks (undo: git config --unset core.hooksPath)"
