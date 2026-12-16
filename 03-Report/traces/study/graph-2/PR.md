# fix max_retries to allow N+1 total attempts

The loop range in `_execute_with_retries` uses `max_attempts` which is incorrectly set to `max(1, retries)` where `retries` is the number of retries, not the total number of attempts (initial + retries).

Review: The diff correctly implements the semantic contract where total attempts equal 1 + max_retries, addressing the off-by-one error identified in the issue.

Verification: verified
