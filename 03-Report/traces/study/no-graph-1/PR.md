# fix max_retries to allow N+1 total attempts

The loop range in `_execute_with_retries` uses `max_attempts` (which is set to `task.max_retries`) instead of `task.max_retries + 1`, causing the total number of attempts to be equal to the retry count rather than the initial attempt plus retries.

Review: The diff correctly implements the semantic contract where `max_attempts = max_retries + 1`, ensuring that `max_retries=N` results in `N+1` total attempts, and fixes the logic for `max_retries=0`.

Verification: verified
