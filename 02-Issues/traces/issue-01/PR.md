# fix max_retries to allow N+1 total attempts

The loop range in _execute_with_retries uses max_attempts (derived from max_retries) as the total number of attempts, rather than 1 + max_retries.

Review: The diff correctly implements the N+1 attempt logic by setting max_attempts to 1 + retries and adjusting the retry boundary check.

Verification: verified
