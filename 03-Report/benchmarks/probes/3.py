import json
import inspect
from taskflow.models import TaskSpec, Workflow
from taskflow.runner import TaskRunner
from taskflow.reporter import format_report


def test_preview_never_invokes_handlers():
    calls = []
    flow = Workflow(name="demo")
    flow.add_task(TaskSpec(name="one", command="emit"))
    runner = TaskRunner({"emit": lambda params, up: calls.append(1)})
    assert "dry_run" in inspect.signature(runner.run).parameters
    report = runner.run(flow, dry_run=True)
    assert not calls
    serialized = json.loads(format_report(report, fmt="json"))
    assert serialized["dry_run"] is True
    assert serialized["tasks"]["one"]["status"] == "pending"
    assert serialized["execution_order"] == ["one"]
    assert serialized["tasks"]["one"]["attempts"] == 0
