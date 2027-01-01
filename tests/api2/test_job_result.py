
from middlewared.test.integration.utils import call, mock
import pytest


def test_job_result():
    with mock("test.test1", """
        from middlewared.api import api_method
        from middlewared.api.base import Secret, model
        from middlewared.service import job

        @model
        class MockArgs:
            pass

        @model
        class MockResult:
            result: Secret[str]

        @api_method(MockArgs, MockResult, private=True)
        @job()
        def mock(self, job, *args):
            return "canary"
    """):
        job_id = call("test.test1")

        result = call("core.job_wait", job_id, job=True)
        # Waiting for result should give unredacted version
        assert result == "canary"

        # Querying by default should redact
        job = call("core.get_jobs", [["id", "=", job_id]], {"get": True})
        assert job["result"] == "********"

        # but we should also be able to get unredacted result if needed
        job = call("core.get_jobs", [["id", "=", job_id]], {"get": True, "extra": {"raw_result": True}})
        assert job["result"] == "canary"


@pytest.mark.timeout(30)
def test_job_not_a_job():
    nonexistent_job_id = 2 << 31
    with mock("test.test1", return_value=nonexistent_job_id):
        with pytest.raises(Exception, match="The method is not a job"):
            # It expects to get a job id as a result, so, without proper checks, it waits for a nonexistent job and
            # times out
            call("test.test1", job=True)
