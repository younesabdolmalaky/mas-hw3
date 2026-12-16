from taskflow.graph import WorkflowGraph
from taskflow.models import TaskSpec, Workflow, CycleDetectedError
import pytest


def test_distinguish_shared_child_from_cycle():
    wf = Workflow(name="diamond")
    for n, parents in [("r", []), ("a", ["r"]), ("b", ["r"]), ("c", ["a", "b"])]:
        wf.add_task(TaskSpec(name=n, command="run", depends_on=parents))
    try:
        order = WorkflowGraph(wf).topological_sort()
    except CycleDetectedError:
        assert False, "A common descendant is not necessarily a cycle"
    assert order[0] == "r" and order[-1] == "c"
    wf.tasks["r"].depends_on.append("c")
    with pytest.raises(CycleDetectedError):
        WorkflowGraph(wf).topological_sort()
