# fix max_retries to allow N+1 total attempts

The loop range in _execute_with_retries uses max_attempts (which equals retries) instead of max_attempts + 1, causing one fewer execution than the configured retries plus initial attempt.

Review: The change correctly implements the N+1 attempt logic by setting max_attempts to 1 + retries, ensuring that max_retries=N results in N retries after the initial attempt.

Verification: verified
