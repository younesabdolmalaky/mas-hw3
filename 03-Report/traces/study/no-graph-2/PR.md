# fix max_retries to allow N+1 total attempts

The loop range in _execute_with_retries uses max_attempts which is set to task.max_retries, resulting in N total attempts instead of N+1.

Review: The diff correctly implements the semantic contract where `max_attempts = 1 + max_retries`, ensuring that `max_retries=N` results in `N + 1` total attempts, and fixes the logic for `max_retries=0`.

Verification: verified
