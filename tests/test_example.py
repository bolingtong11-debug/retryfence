import unittest

from examples.review_comment import run_example


class ReviewExampleTests(unittest.TestCase):
    def test_lost_http_response(self):
        self.assertEqual(
            {
                "posts_received": 1,
                "state_on_retry": "unknown",
                "verified_reference": "review-1",
                "final_state": "accepted",
                "pending_after": 0,
            },
            run_example(),
        )
