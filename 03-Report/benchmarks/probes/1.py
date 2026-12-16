"""Independent behavioral contract based on public ISSUE-01."""

from taskflow.models import TaskSpec, Workflow
from taskflow.runner import TaskRunner


def test_retry_boundaries():
    for retries in (0, 1, 2):
        calls = []

        def flaky(params, upstream):
            calls.append(True)
            if len(calls) < 3:
                raise ValueError("intermittent")
            return "done"

        flow = Workflow(name="boundary")
        flow.add_task(TaskSpec(name="x", command="flaky", max_retries=retries))
        report = TaskRunner(registry={"flaky": flaky}).run(flow)
        assert len(calls) == retries + 1
        assert report.results["x"].attempts == len(calls)
        assert report.succeeded == (retries == 2)
