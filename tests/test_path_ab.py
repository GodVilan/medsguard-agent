import unittest
from unittest.mock import patch
import json
import sys
import os
import datetime

# Add scripts directory to path to import process_log
scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".agents", "skills", "medication_tracker", "scripts"))
sys.path.insert(0, scripts_dir)
import process_log

class TestParserFallbacks(unittest.TestCase):
    @patch("google.genai.Client")
    def test_path_b_unknown_med_fallback_no_echo(self, mock_client):
        """
        Tests that if the LLM extracts an unknown medication, 
        the Python fallback does NOT echo the untrusted input (Path B leak).
        """
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = '{"medication": "Fentanyl", "status": "taken"}'
        
        pipeline = process_log.LogProcessPipeline()
        result = pipeline.run("I took my Fentanyl")
        
        self.assertEqual(result.get("type"), "clarification")
        question = result.get("question", "").lower()
        
        self.assertNotIn("fentanyl", question, "Path B Leak: Unknown medication echoed in fallback!")
        self.assertIn("didn't recognize that medication", question)

    @patch("google.genai.Client")
    def test_path_a_clarification_sanitized(self, mock_client):
        """
        Tests that if the LLM ignores instructions and returns a clarification 
        containing an unknown medication, the parser ignores it and falls back 
        to the deterministic axis checks without echoing.
        """
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = '{"clarification": "Did you mean Fentanyl?"}'
        
        pipeline = process_log.LogProcessPipeline()
        result = pipeline.run("I took Fentanyl")
        
        self.assertEqual(result.get("type"), "clarification")
        question = result.get("question", "").lower()
        
        self.assertNotIn("fentanyl", question, "Path A Leak: LLM free-form clarification bypassed sanitizer!")
        self.assertIn("didn't recognize that medication", question)

    @patch("google.genai.Client")
    def test_status_ambiguous_targeted(self, mock_client):
        """
        Tests that missing status yields a status-specific question using 
        the validated medication name.
        """
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = '{"medication": "Lisinopril", "status": null}'
        
        pipeline = process_log.LogProcessPipeline()
        result = pipeline.run("I had my Lisinopril")
        
        self.assertEqual(result.get("type"), "clarification")
        question = result.get("question", "").lower()
        self.assertIn("lisinopril", question)
        self.assertIn("take, skip, or miss", question)

    @patch("google.genai.Client")
    def test_dose_ambiguous_targeted(self, mock_client):
        """
        Tests that a valid medication with multiple schedules yields a 
        dose-specific question, not a generic fallback.
        """
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = '{"medication": "Metformin", "status": "taken"}'
        
        pipeline = process_log.LogProcessPipeline()
        # Set to 14:00 local time to make 08:00 and 20:00 equidistant
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T14:00:00-05:00"
        result = pipeline.run("I took my Metformin")
        
        self.assertEqual(result.get("type"), "clarification")
        question = result.get("question", "").lower()
        self.assertIn("metformin", question)
        self.assertIn("08:00 and 20:00", question)
        self.assertIn("which dose did you take", question)
        del os.environ["TEST_SUBMISSION_DT"]

    @patch("google.genai.Client")
    def test_both_null_fallback(self, mock_client):
        """
        Tests that if both medication and status are null, 
        it safely falls back to the generic unknown medication question.
        """
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = '{"medication": null, "status": null}'
        
        pipeline = process_log.LogProcessPipeline()
        result = pipeline.run("What is the weather?")
        
        self.assertEqual(result.get("type"), "clarification")
        question = result.get("question", "").lower()
        self.assertIn("didn't recognize that medication", question)

    @patch("google.genai.Client")
    def test_empty_json_fallback(self, mock_client):
        """
        Tests that empty JSON safely falls back to the generic unknown medication question.
        """
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = '{}'
        
        pipeline = process_log.LogProcessPipeline()
        result = pipeline.run("Test empty")
        
        self.assertEqual(result.get("type"), "clarification")
        question = result.get("question", "").lower()
        self.assertIn("didn't recognize that medication", question)

    @patch("google.genai.Client")
    def test_malformed_json_fallback_regex(self, mock_client):
        """
        Tests that completely malformed output falls back to regex parser,
        and regex parser handles it securely.
        """
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = 'This is not JSON at all'
        
        pipeline = process_log.LogProcessPipeline()
        result = pipeline.run("I took Fentanyl") # Fentanyl isn't a valid regex match
        
        self.assertEqual(result.get("type"), "clarification")
        question = result.get("question", "").lower()
        self.assertNotIn("fentanyl", question)
        self.assertIn("couldn't recognize the medication", question) # regex specific string

    @patch("google.genai.Client")
    def test_regex_fallback_taken(self, mock_client):
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = 'malformed'
        pipeline = process_log.LogProcessPipeline()
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T09:00:00-05:00"
        result = pipeline.run("I took my Lisinopril")
        self.assertEqual(result.get("params", {}).get("arguments", {}).get("status"), "taken")
        del os.environ["TEST_SUBMISSION_DT"]

    @patch("google.genai.Client")
    def test_regex_fallback_negation_havent(self, mock_client):
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = 'malformed'
        pipeline = process_log.LogProcessPipeline()
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T09:00:00-05:00"
        result = pipeline.run("I haven't taken my Metformin")
        self.assertEqual(result.get("type"), "clarification")
        self.assertNotIn("status", result.get("params", {}).get("arguments", {}) if result.get("params") else {})
        del os.environ["TEST_SUBMISSION_DT"]

    @patch("google.genai.Client")
    def test_regex_fallback_negation_didnt(self, mock_client):
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = 'malformed'
        pipeline = process_log.LogProcessPipeline()
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T09:00:00-05:00"
        result = pipeline.run("I didn't take my Metformin")
        self.assertEqual(result.get("type"), "clarification")
        self.assertNotIn("status", result.get("params", {}).get("arguments", {}) if result.get("params") else {})
        del os.environ["TEST_SUBMISSION_DT"]

    @patch("google.genai.Client")
    def test_regex_fallback_negation_forgot(self, mock_client):
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = 'malformed'
        pipeline = process_log.LogProcessPipeline()
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T09:00:00-05:00"
        result = pipeline.run("I forgot to take my Lisinopril")
        self.assertEqual(result.get("params", {}).get("arguments", {}).get("status"), "missed")
        del os.environ["TEST_SUBMISSION_DT"]
        
    @patch("google.genai.Client")
    def test_regex_fallback_adversarial_intervening(self, mock_client):
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = 'malformed'
        pipeline = process_log.LogProcessPipeline()
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T09:00:00-05:00"
        
        # Test 1: intervening word
        res1 = pipeline.run("I have not yet taken my Metformin")
        self.assertEqual(res1.get("type"), "clarification")
        self.assertIn("Did you take, skip, or miss your Metformin?", res1.get("question", ""))
        
        # Test 2: multiple intervening words
        res2 = pipeline.run("I haven't really fully taken my Metformin")
        self.assertEqual(res2.get("type"), "clarification")
        self.assertIn("Did you take, skip, or miss your Metformin?", res2.get("question", ""))
        
        del os.environ["TEST_SUBMISSION_DT"]

    @patch("google.genai.Client")
    def test_regex_fallback_greedy_negation(self, mock_client):
        mock_response = mock_client.return_value.models.generate_content.return_value
        mock_response.text = 'malformed'
        pipeline = process_log.LogProcessPipeline()
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T09:00:00-05:00"
        
        # The {0,3} word gap shouldn't match "did not think I would forget, so I took"
        # because "think I would forget, so I" is 6 words, which exceeds {0,3}
        res = pipeline.run("I did not think I would forget, so I took my Lisinopril")
        # Should extract 'taken' correctly because the negation is too far from 'took'
        self.assertEqual(res.get("params", {}).get("arguments", {}).get("status"), "taken")
        
        del os.environ["TEST_SUBMISSION_DT"]

    def test_retrospective_slot_never_future(self):
        # Even if 22:00 is closer to 08:00 tomorrow than 08:00 today, a 'taken' status
        # is retrospective and must NEVER pick a future date.
        pipeline = process_log.LogProcessPipeline()
        os.environ["TEST_SUBMISSION_DT"] = "2026-07-05T22:00:00-05:00"
        
        # We manually inject the context variables to skip LLM API
        context = process_log.PipelineContext("I took my 8am Metformin")
        context.timestamp = datetime.datetime.fromisoformat("2026-07-05T22:00:00-05:00")
        context.medication = "Metformin"
        context.status = "taken"
        context.slot_hint = "08:00" # Explicit hint ensures we check the date resolution specifically
        
        resolve_node = process_log.ResolveScheduleNode()
        resolve_node.execute(context)
        
        self.assertEqual(context.scheduled_slot, "08:00")
        self.assertEqual(context.slot_date, "2026-07-05") # MUST be today, not 07-06!
        
        del os.environ["TEST_SUBMISSION_DT"]

if __name__ == '__main__':
    unittest.main()
