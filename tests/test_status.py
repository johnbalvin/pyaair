import unittest
from datetime import date

from pyaair.status import (
    _embedded_payloads,
    _flight_date,
    _flight_number,
    _text_status,
)


class FlightStatusParsingTests(unittest.TestCase):
    def test_normalizes_flight_number(self):
        self.assertEqual(_flight_number("AA100"), "100")
        self.assertEqual(_flight_number(100), "100")
        with self.assertRaises(ValueError):
            _flight_number("AAXYZ")

    def test_formats_aa_status_date(self):
        parsed, formatted = _flight_date("2026-12-04")
        self.assertEqual(parsed, date(2026, 12, 4))
        self.assertEqual(formatted, "2026,12,4")

    def test_extracts_embedded_flight_payload(self):
        html = """
        <html><script type="application/json">
        {"data":{"flightStatus":{"flightNumber":"AA100","status":"On time",
          "departureAirport":"JFK","arrivalAirport":"LHR"}}}
        </script></html>
        """
        payload = _embedded_payloads(html)
        self.assertEqual(payload["status"], "On time")
        self.assertEqual(payload["departureAirport"], "JFK")

    def test_extracts_visible_status_fallback(self):
        html = """
        <html><body>
          <h1>Flight status</h1>
          <span>Status</span><strong>Delayed</strong>
          <span>Departure</span><strong>JFK</strong>
          <span>Arrival</span><strong>LHR</strong>
        </body></html>
        """
        payload = _text_status(html)
        self.assertEqual(payload["status"], "Delayed")
        self.assertEqual(payload["departure"]["airport"], "JFK")
        self.assertEqual(payload["arrival"]["airport"], "LHR")


if __name__ == "__main__":
    unittest.main()
