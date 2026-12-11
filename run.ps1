# One command: deterministic verification + gate verdict for one case.
# Usage: .\run.ps1
#        .\run.ps1 -Constraints cases/case_f_pin_conflict/constraints.json -Old cases/case_f_pin_conflict/old_device.json -Device devices/stm32f407vet6.json
param(
    [string]$Constraints = "cases/case_b_clock/constraints.json",
    [string]$Old = "cases/case_b_clock/old_device.json",
    [string]$Elf = "cases/case_b_clock/fw.elf",
    [string]$Device = "devices/stm32f407vgt6.json"
)
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"

python tools/verify.py --skip-models
if ($LASTEXITCODE -ne 0) { Write-Host "deterministic verification failed; stop."; exit 1 }

$gateArgs = @("tools/gate.py", "--constraints", $Constraints, "--old", $Old, "--device", $Device)
if ($Elf) { $gateArgs += @("--elf", $Elf) }
python @gateArgs
exit $LASTEXITCODE
