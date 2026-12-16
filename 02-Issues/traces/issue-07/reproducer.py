from taskflow.models import TaskSpec, TaskStatus
from taskflow.parser import parse_workflow
from taskflow.runner import TaskRunner


def test_conditions():
    assert "when" in TaskSpec.__dataclass_fields__
    workflow = parse_workflow("""workflow: conditional
task start:
  command: color
task deploy:
  command: run
  depends_on: start
  when: upstream.start == green
task recover:
  command: run
  depends_on: start
  when: on_failure
task clean:
  command: run
  depends_on: start
  when: always
""")
    report = TaskRunner({"color": lambda p, u: "green", "run": lambda p, u: 1}).run(workflow)
    assert report.results["recover"].status == TaskStatus.SKIPPED
    assert report.results["deploy"].output == report.results["clean"].output == 1
    assert report.succeeded
