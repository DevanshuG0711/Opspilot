# Slow downstream dependency

## Symptoms
- Caller logs show "timed out" and returns 504
- The dependency logs status 200 but latency_ms is very high
- Dependency error count may be zero

## Checks
1. Compare the dependency's latency_ms with its normal value.
2. Check the dependency's recent deploys and resource metrics.

## Fix
- Investigate the slow service first; do not restart the caller.
- If a deploy caused it: roll back the dependency (needs approval).