import pytest
from taskflow.models import WorkflowParseError
from taskflow.parser import parse_workflow


def test_comments_and_duplicates():
    source = "workflow: alpha\ntask x:\n  command: echo # note\n  param count=4 # integer\n"
    spec = parse_workflow(source).tasks["x"]
    assert spec.command == "echo" and spec.params["count"] == 4
    with pytest.raises(WorkflowParseError):
        parse_workflow(source + "task x:\n  command: echo\n")
