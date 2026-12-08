# Database connection pool exhausted

## Symptoms
- Logs show "connection pool exhausted" or error db_pool_exhausted
- Service returns 500 on endpoints that touch the database
- Callers of the service see 502 errors

## Checks
1. Look at recent deploys for a change to pool size or DB settings.
2. Compare request rate with pool size.

## Fix
- If a recent deploy reduced the pool: roll back to the previous version (needs approval).
- Otherwise: raise the pool size and restart (needs approval).