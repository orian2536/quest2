"""
extract_agent_prompt() must return ONLY the text actually sent to the
stage-1 agent as its system prompt - not the human-facing explanation of
why the experiment is built that way, which sits right after it in
prompt.md under its own heading.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_single_agent import extract_agent_prompt, PROMPT_MD


class ExtractAgentPromptTests(unittest.TestCase):
    def test_returns_only_the_real_prompt(self):
        prompt = extract_agent_prompt(PROMPT_MD)
        self.assertIn("אתה עוזר תכנון טיולים", prompt)
        self.assertTrue(prompt.rstrip().endswith("בלי טקסט נוסף מסביב."))

    def test_does_not_leak_the_explanatory_paragraphs(self):
        prompt = extract_agent_prompt(PROMPT_MD)
        self.assertNotIn("זהו הפרומפט המלא והיחיד שניתן לסוכן", prompt)
        self.assertNotIn("בהרצה בפועל, מצורפים לפרומפט הזה", prompt)


if __name__ == "__main__":
    unittest.main()
