# Runs only after the interactive uninstaller has confirmed the opt-in.
$ErrorActionPreference = 'Stop'
$service = 'LinguaFloat OpenAI API'
$root = Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'LinguaFloat'
$paths = @('config.json', 'config.tmp') | ForEach-Object { Join-Path $root $_ }
foreach ($path in @($root) + $paths) {
    if ((Test-Path -LiteralPath $path) -and ((Get-Item -Force -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refusing a redirected settings path.'
    }
}
$ids = @('openai', 'default')
foreach ($path in $paths) {
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        $config = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($provider in $config.providers) {
            if ($provider.id -isnot [string] -or !$provider.id -or $provider.id.Contains([char]0)) {
                throw 'Invalid provider ID; leaving settings in place.'
            }
            $ids += $provider.id
        }
    }
}
Add-Type -TypeDefinition @"
using System.Runtime.InteropServices;
public static class LocalSettingsCredential {
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern bool CredDelete(string name, uint type, uint flags);
}
"@
# Windows keyring uses a service target and per-profile compound targets.
# Never enumerate or read credential values. Environment-provided keys are not ours.
$targets = @($service) + @($ids | Sort-Object -Unique | ForEach-Object { "$_@$service" })
foreach ($target in $targets) {
    if (![LocalSettingsCredential]::CredDelete($target, 1, 0)) {
        $err = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        if ($err -ne 1168) { throw "Credential cleanup failed ($err)." }
    }
}
foreach ($path in $paths) {
    if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force }
}
