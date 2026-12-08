# Disk full

## Symptoms
- Logs show "no space left on device" or error disk_full
- Metric disk_used_percent above 90
- Writes fail with 500 errors, reads may still work

## Checks
1. Confirm disk_used_percent in metrics.
2. Do NOT roll back a deploy unless it started writing much more data.

## Fix
- Free disk space: rotate and delete old logs, clear temp files (needs approval).
- Add an alert for disk_used_percent above 85.