"""Regression coverage for lane-aware startup recovery queries."""

from datetime import datetime, timedelta, timezone
import tempfile
import unittest

from voice_platform.outbound import OutboundRequest, OutboundStore


class OutboundRecoveryTests(unittest.TestCase):
    def test_nullable_lane_and_programmatic_lane_queries_run(self):
        with tempfile.TemporaryDirectory() as folder:
            store = OutboundStore(f"{folder}/calls.sqlite3")
            store.initialize()
            now = datetime.now(timezone.utc)
            request = OutboundRequest(
                customer_id="customer",
                number_id="number",
                destinations=("+14155550100",),
                mode="immediate",
            )
            batch = store.submit(request, "programmatic-recovery", dispatch_lane="programmatic")
            store.claim_jobs(batch.batch_id, (batch.jobs[0].job_id,), now - timedelta(minutes=2))

            # Both calls exercise the nullable-parameter predicate used by Postgres.
            self.assertEqual(store.active_jobs()[0].job_id, batch.jobs[0].job_id)
            recovered = store.mark_uncertain(60, now, "programmatic")

            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0].status, "uncertain")
            self.assertEqual(store.active_jobs("programmatic")[0].job_id, recovered[0].job_id)

            api_batch = store.submit(request, "api-recovery", dispatch_lane="api")
            store.claim_jobs(api_batch.batch_id, (api_batch.jobs[0].job_id,), now - timedelta(minutes=2))
            recovered_all = store.mark_uncertain(60, now)
            self.assertEqual(tuple(job.job_id for job in recovered_all), (api_batch.jobs[0].job_id,))


if __name__ == "__main__":
    unittest.main()
