# ISSUE-07: Add conditional task execution (`when:` directive)

The TaskRunner._run_single_task method lacks logic to evaluate the 'when' directive, causing it to always skip tasks if upstream dependencies are not in SUCCESS or CACHED status, ignoring 'always', 'on_failure', or conditional expressions.

Review: The implementation correctly handles all three specified 'when' directives ('always', 'on_failure', and 'upstream.<dep> == <value>') and maintains the default behavior for when 'when' is None, including the requirement that SKIPPED tasks do not cause ExecutionReport.succeeded to be False.

Verification: verified
