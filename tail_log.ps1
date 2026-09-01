# Tail agent_debug.log with UTF-8 (fixes garbled Chinese on GBK Windows consoles).
$ErrorActionPreference = "Stop"
$logFile = Join-Path $PSScriptRoot "log\agent_debug.log"
$tail = 50
if ($args.Count -ge 1) { $tail = [int]$args[0] }

$utf8 = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = $utf8
if ($Host.Name -eq "ConsoleHost") {
    [Console]::OutputEncoding = $utf8
    chcp 65001 | Out-Null
}

Get-Content -LiteralPath $logFile -Wait -Tail $tail -Encoding UTF8