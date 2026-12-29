import unittest
import requests

class TestValgalinnProductionAPIErilised(unittest.TestCase):
    def setUp(self):
        # The production API endpoint to test
        self.url_base = lambda object: f"http://valgalinn.ee/api/{object}/?erilised=2026-03-15"
        # Optional: Custom headers, e.g. User-Agent to avoid being blocked by bots filters
        self.headers = {
            "User-Agent": "Valgalinn-APITest/1.0"
        }

    def test_api_returns_valid_json(self):
        for object in ['artikkel', 'isik', 'organisatsioon', 'objekt']:
            self.url = self.url_base(object)
            # 1. Send the GET request (using a timeout is good practice for production tests)
            try:
                response = requests.get(self.url, headers=self.headers, timeout=10)
            except requests.RequestException as e:
                self.fail(f"API request failed entirely: {e}")

            # 2. Assert HTTP Status Code is 200 OK
            self.assertEqual(
                response.status_code, 
                200, 
                f"Expected status code 200, but got {response.status_code}. Response: {response.text[:100]}"
            )

            # 3. Assert Content-Type header indicates JSON
            content_type = response.headers.get('Content-Type', '')
            self.assertIn(
                'application/json', 
                content_type.lower(), 
                f"Expected 'application/json' in Content-Type, but got '{content_type}'"
            )

            # 4. Assert the response body is valid JSON
            try:
                json_data = response.json()
                # Depending on your DRF setup, it usually returns a dict (paginated) or list
                self.assertIsInstance(
                    json_data, 
                    (dict, list), 
                    "Parsed JSON should be a dictionary or a list"
                )
            except ValueError as e:
                self.fail(f"Response body is not valid JSON. Decode Error: {e}")

if __name__ == '__main__':
    unittest.main()
