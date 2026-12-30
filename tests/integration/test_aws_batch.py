"""T2. Test an existing-queue adapter without looking up any AWS credentials."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from compute_runners.aws_batch import reconnect, request_digest, submit

PREFIX = "arn:aws:batch:eu-west-1:123456789012:"
REQUEST = {"schema": "compute-runners.aws-batch/v1", "command": ["python", "example.py"],
           "name": "example", "queue": PREFIX + "job-queue/research",
           "definition": PREFIX + "job-definition/example:3", "timeout_seconds": 60,
           "access_sha256": "a" * 64, "retention_sha256": "b" * 64,
           "reserved_microusd": 100, "budget_microusd": 100}
JOB = {"jobName": "example", "jobId": "id-1", "jobQueue": REQUEST["queue"],
       "jobDefinition": REQUEST["definition"], "status": "RUNNING", "container": {"logStreamName": "s"}}


class Batch(unittest.TestCase):
    def setUp(self):
        self.dest = Path(self.enterContext(TemporaryDirectory())) / "attempt"
        self.client = Mock(meta=SimpleNamespace(region_name="eu-west-1",
                            config=SimpleNamespace(retries={"total_max_attempts": 1})))
        self.client.submit_job.return_value = {"jobName": "example", "jobId": "id-1"}
        self.client.describe_jobs.return_value = {"jobs": [JOB]}
        self.digest = request_digest(REQUEST)

    def start(self):
        return submit(self.client, REQUEST, self.dest, expected_request_sha256=self.digest)

    def test_submit_cancel_and_observe_terminal_after_reconnect(self):
        handle = self.start()
        self.client.submit_job.assert_called_once_with(
            jobName="example", jobQueue=REQUEST["queue"], jobDefinition=REQUEST["definition"],
            containerOverrides={"command": REQUEST["command"]}, timeout={"attemptDurationSeconds": 60},
            retryStrategy={"attempts": 1})
        self.assertEqual(handle.status()["log_stream"], "s")
        self.assertEqual(handle.cancel()["state"], "termination_acknowledged")
        self.client.terminate_job.assert_called_once_with(jobId="id-1", reason="Cancelled by execution owner")
        self.client.describe_jobs.return_value = {"jobs": [{**JOB, "status": "FAILED"}]}
        recovered = reconnect(self.client, self.dest, expected_request_sha256=self.digest, expected_job_id="id-1")
        self.assertEqual(recovered.wait(timeout_seconds=1)["state"], "FAILED")
        self.assertIsNone(recovered.cancel()["billed_microusd"])
        self.assertEqual(self.client.terminate_job.call_count, 1)
        with self.assertRaises(ValueError):
            reconnect(self.client, self.dest, expected_request_sha256=self.digest, expected_job_id="wrong")

    def test_no_blind_repeat_even_after_lost_reply(self):
        self.client.submit_job.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.start()
        self.assertTrue((self.dest / "dispatch.json").exists())
        self.assertFalse((self.dest / "submitted.json").exists())
        with self.assertRaises(FileExistsError):
            self.start()
        self.assertEqual(self.client.submit_job.call_count, 1)

    def test_unknown_and_observation_timeout_never_resubmit(self):
        handle = self.start()
        self.client.describe_jobs.return_value = {"jobs": []}
        self.assertEqual(handle.cancel()["state"], "unknown")
        with patch("compute_runners.aws_batch.monotonic", side_effect=[0, 0, 2, 2]):
            with self.assertRaises(TimeoutError):
                handle.wait(timeout_seconds=1)
        self.client.describe_jobs.return_value = {"jobs": [{**JOB, "jobQueue": "other"}]}
        with self.assertRaises(ValueError):
            handle.cancel()
        self.client.terminate_job.assert_not_called()
        self.assertEqual(self.client.submit_job.call_count, 1)

    def test_admission_before_attempt_or_call(self):
        for change in ({"timeout_seconds": True}, {"name": "other"}, {"budget_microusd": 99},
                       {"definition": "floating"}, {"access_sha256": ""}, {"retention_sha256": None}):
            with self.assertRaises(ValueError):
                submit(self.client, {**REQUEST, **change}, self.dest, expected_request_sha256=self.digest)
        self.client.meta.config.retries["total_max_attempts"] = 2
        with self.assertRaises(ValueError):
            self.start()
        self.assertFalse(self.dest.exists())
        self.client.submit_job.assert_not_called()
