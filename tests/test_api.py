import unittest
from unittest.mock import Mock, patch

from httpx import ASGITransport, AsyncClient

from grammar_checker.api import create_app
from grammar_checker.engines import Edit, EngineFailure, Result


TOKEN = "tests-only-token-" * 3
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TEXT = "I have a updated estimate. Open settings.json."


class ApiTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lt = Mock()
        filename_offset = TEXT.index("json")
        self.lt.check.return_value = Result(edits=[
            Edit(7, 8, "a", "an", "article", "Use 'an' before a vowel sound.", "lt", "EN_A_VS_AN"),
            Edit(filename_offset, filename_offset + 4, "json", "Jason", "spelling", "Spelling suggestion.", "lt"),
        ])
        self.qwen = Mock()
        self.qwen.check.return_value = Result()
        self.client = self.open_client(self.qwen)

    def open_client(self, qwen):
        app = create_app(self.lt, qwen, api_token=TOKEN)
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1")
        self.addAsyncCleanup(client.aclose)
        return client

    async def review(self, **extra):
        response = await self.client.post("/check", json={"text": TEXT, **extra}, headers=AUTH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    async def apply(self, receipt, ids):
        return await self.client.post("/apply", json={"receipt": receipt, "suggestion_ids": ids}, headers=AUTH)

    async def test_authenticated_health_and_local_host_validation(self):
        self.assertEqual((await self.client.get("/health")).status_code, 401)
        self.assertEqual((await self.client.post("/check", json={"text": TEXT})).status_code, 401)
        headers = {**AUTH, "Host": "example.org"}
        self.assertEqual((await self.client.get("/health", headers=headers)).status_code, 400)
        response = await self.client.get("/health", headers=AUTH)
        self.assertEqual(response.json(), {"status": "ok", "qwen_configured": True})
        self.lt.check.assert_not_called()

    async def test_check_and_apply_accept_only_signed_suggestion_ids(self):
        document = await self.review()
        self.assertEqual(document["review"]["preview"], TEXT)
        self.assertFalse(document["review"]["automatic_enabled"])
        self.assertEqual([s["edit"]["replacement"] for s in document["review"]["suggestions"]], ["an"])
        self.assertEqual(document["review"]["engines"][0]["rejected"], 1)
        self.qwen.check.assert_not_called()
        self.assertEqual((await self.apply(document["receipt"], [])).json(), {"preview": TEXT})
        expected = {"preview": "I have an updated estimate. Open settings.json."}
        self.assertEqual((await self.apply(document["receipt"], [1])).json(), expected)
        self.assertEqual((await self.apply(document["receipt"], [2])).status_code, 422)
        self.assertEqual((await self.apply(document["receipt"], [True])).status_code, 422)

    async def test_tampered_expired_and_previous_process_receipts_fail(self):
        with patch("grammar_checker.api.time", return_value=1000):
            document = await self.review()
            receipt = document["receipt"]
            tampered = ("A" if receipt[0] != "A" else "B") + receipt[1:]
            self.assertEqual((await self.apply(tampered, [1])).status_code, 409)
            restarted = self.open_client(self.qwen)
            response = await restarted.post("/apply", json={"receipt": receipt, "suggestion_ids": [1]}, headers=AUTH)
            self.assertEqual(response.status_code, 409)
        with patch("grammar_checker.api.time", return_value=document["expires_at"]):
            self.assertEqual((await self.apply(receipt, [1])).status_code, 409)

    async def test_bounded_body_and_private_validation_errors(self):
        invalid = await self.client.post("/check", json={"text": "private sentence", "extra": True}, headers=AUTH)
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("private sentence", invalid.text)
        self.assertEqual((await self.client.post("/check", content=TEXT, headers=AUTH)).status_code, 415)
        self.assertEqual((await self.client.post("/check", json={"text": " "}, headers=AUTH)).status_code, 422)
        with patch("grammar_checker.api._MAX_CHECK_BODY", 16):
            response = await self.client.post("/check", json={"text": TEXT}, headers=AUTH)
            self.assertEqual(response.status_code, 413)
            headers = {**AUTH, "Content-Type": "application/json"}
            async def chunks():
                yield b"1234567890"
                yield b"1234567890"

            chunked = await self.client.post("/check", content=chunks(), headers=headers)
            self.assertEqual(chunked.status_code, 413)
        self.lt.check.assert_not_called()

    async def test_optional_qwen_failure_preserves_language_tool_findings(self):
        self.qwen.check.side_effect = EngineFailure("request timed out")
        document = (await self.review(include_qwen=True))["review"]
        self.assertEqual([engine["status"] for engine in document["engines"]], ["ok", "failed"])
        self.assertEqual(len(document["suggestions"]), 1)
        self.client = self.open_client(None)
        document = (await self.review(include_qwen=True))["review"]
        self.assertEqual([engine["status"] for engine in document["engines"]], ["ok", "unavailable"])

    async def test_conflicting_suggestions_require_a_choice(self):
        self.lt.check.return_value = Result(edits=[Edit(11, 15, "lose", "lost", "grammar", "Suggestion.", "lt")])
        self.qwen.check.return_value = Result(edits=[Edit(11, 15, "lose", "loose", "spelling", "Suggestion.", "llm")])
        response = await self.client.post("/check", json={"text": "The lid is lose.", "include_qwen": True}, headers=AUTH)
        self.assertEqual(response.status_code, 200, response.text)
        receipt = response.json()["receipt"]
        self.assertEqual((await self.apply(receipt, [1, 2])).status_code, 422)
        self.assertEqual((await self.apply(receipt, [2])).json(), {"preview": "The lid is loose."})


if __name__ == "__main__":
    unittest.main()
