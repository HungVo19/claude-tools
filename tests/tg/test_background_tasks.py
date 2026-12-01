import json
import os
import tempfile
import unittest
from unittest import mock

from bridge import transcripts


def launch_agent(aid, ts="2026-12-01T04:40:00.000Z"):
    return {"type": "user", "timestamp": ts,
            "toolUseResult": {"isAsync": True, "status": "async_launched", "agentId": aid}}


def launch_bash(tid, ts="2026-12-01T04:40:00.000Z"):
    return {"type": "user", "timestamp": ts,
            "toolUseResult": {"stdout": "", "backgroundTaskId": tid}}


def done(tid, status="completed", interim=False):
    summary = ('Agent "x" is waiting on its own background work</summary>\n<note>This agent '
               'stopped with background work of its own still running.</note>' if interim
               else 'Agent "x" finished</summary>')
    content = ("<task-notification>\n<task-id>%s</task-id>\n<status>%s</status>\n"
               "<summary>%s\n</task-notification>" % (tid, status, summary))
    return {"type": "queue-operation", "operation": "enqueue", "content": content}


def task_stop(tid):
    """A TaskStop tool result: a stopped task gets no <task-notification>."""
    msg = "Successfully stopped task: %s (sleep 999)" % tid
    return {"type": "user", "timestamp": "2026-12-01T04:41:00.000Z",
            "message": {"role": "user", "content": [
                {"type": "tool_result", "content": json.dumps({"message": msg})}]},
            "toolUseResult": {"message": msg, "task_id": tid, "task_type": "local_bash",
                              "command": "sleep 999"}}


class BackgroundRunningTests(unittest.TestCase):
    def write(self, records, junk=False):
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        self.addCleanup(os.remove, path)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            if junk:
                f.write("not json at all\n{\"broken\": \n")
            for r in records:
                f.write(json.dumps(r) + "\n")
        return path

    def test_running_agent_counts(self):
        self.assertTrue(transcripts.background_running(self.write([launch_agent("a1")])))

    def test_running_bash_counts(self):
        self.assertTrue(transcripts.background_running(self.write([launch_bash("b1")])))

    def test_finished_tasks_do_not_count(self):
        recs = [launch_agent("a1"), launch_bash("b1"), done("a1"), done("b1", "killed")]
        self.assertFalse(transcripts.background_running(self.write(recs)))

    def test_task_stopped_by_taskstop_does_not_count(self):
        recs = [launch_bash("b1"), launch_agent("a1"), task_stop("b1"), task_stop("a1")]
        self.assertFalse(transcripts.background_running(self.write(recs)))

    def test_taskstop_of_another_task_keeps_it_running(self):
        recs = [launch_bash("b1"), task_stop("b2")]
        self.assertTrue(transcripts.background_running(self.write(recs)))

    def test_one_of_two_still_running(self):
        recs = [launch_agent("a1"), launch_agent("a2"), done("a1")]
        self.assertTrue(transcripts.background_running(self.write(recs)))

    def test_non_final_status_keeps_it_running(self):
        recs = [launch_agent("a1"), done("a1", "running")]
        self.assertTrue(transcripts.background_running(self.write(recs)))

    def test_agent_waiting_on_its_own_work_is_still_running(self):
        recs = [launch_agent("a1"), done("a1", interim=True)]
        self.assertTrue(transcripts.background_running(self.write(recs)))
        recs.append(done("a1"))
        self.assertFalse(transcripts.background_running(self.write(recs)))

    def test_launch_before_process_start_ignored(self):
        path = self.write([launch_agent("a1", ts="2026-11-30T00:00:00Z")])
        since = 1796000000.0  # after that launch: the old process is gone
        self.assertFalse(transcripts.background_running(path, since=since))
        self.assertTrue(transcripts.background_running(path, since=since - 10 ** 6))

    def test_bad_input_is_false(self):
        self.assertFalse(transcripts.background_running(""))
        self.assertFalse(transcripts.background_running(None))
        self.assertFalse(transcripts.background_running("Z:/no/such/file.jsonl"))
        self.assertTrue(transcripts.background_running(self.write([launch_agent("a1")], junk=True)))

    def test_scan_is_bounded_to_the_tail(self):
        filler = {"type": "user", "message": {"content": "x" * 1000}}
        recs = [launch_agent("old")] + [filler] * 50
        path = self.write(recs)
        with mock.patch.object(transcripts, "BG_TAIL_BYTES", 10 * 1024):
            self.assertFalse(transcripts.background_running(path))


if __name__ == "__main__":
    unittest.main()
