import unittest

from chat_history import history_user_entry, prompt_size_breakdown, trim_history


class ChatHistoryTests(unittest.TestCase):
    def test_large_resumed_messages_are_hard_capped(self):
        history = [
            {"role": "user", "content": "x" * 199_104},
            {"role": "assistant", "content": "y" * 30_000},
        ]
        result = trim_history(history)
        self.assertEqual(len(result), 2)
        self.assertLessEqual(max(len(item["content"]) for item in result), 4_000)
        self.assertLessEqual(sum(len(item["content"]) for item in result), 12_000)
        self.assertIn("[Earlier content truncated", result[0]["content"])

    def test_history_drops_old_turns_to_respect_total_budget(self):
        history = []
        for index in range(6):
            history.extend([
                {"role": "user", "content": f"question {index} " + "u" * 3_900},
                {"role": "assistant", "content": f"answer {index} " + "a" * 3_900},
            ])
        result = trim_history(history)
        self.assertLessEqual(len(result), 8)
        self.assertLessEqual(sum(len(item["content"]) for item in result), 12_000)
        self.assertEqual(result[0]["role"], "user")


    def test_prompt_size_breakdown_separates_image_payload_from_text(self):
        messages = [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "earlier question"},
            {"role": "assistant", "content": "earlier answer"},
            {"role": "user", "content": [
                {"type": "text", "text": "Describe this image"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "x" * 100}},
            ]},
        ]
        sizes = prompt_size_breakdown(messages)
        self.assertEqual(sizes["system_chars"], len("system prompt"))
        self.assertEqual(sizes["history_chars"], len("earlier question") + len("earlier answer"))
        self.assertEqual(sizes["user_text_chars"], len("Describe this image"))
        self.assertEqual(sizes["image_payload_chars"], len("data:image/png;base64," + "x" * 100))

    def test_attachment_history_keeps_name_not_extracted_content(self):
        entry = history_user_entry(
            "Summarize this document",
            ["report.pdf"],
        )
        self.assertEqual(entry["role"], "user")
        self.assertIn("Summarize this document", entry["content"])
        self.assertIn("report.pdf", entry["content"])
        self.assertNotIn("private document body", entry["content"])


if __name__ == "__main__":
    unittest.main()
