import json
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

from bs4 import BeautifulSoup
from curl_cffi import requests


class FlightStatusError(RuntimeError):
    """Raised when American Airlines does not return flight-status content."""


HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/152.0.0.0 Safari/537.36"
    ),
}


def _flight_date(value: str | date | datetime) -> tuple[date, str]:
    if isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    else:
        try:
            parsed = date.fromisoformat(value)
        except (TypeError, ValueError) as error:
            raise ValueError("date must use YYYY-MM-DD format") from error
    return parsed, f"{parsed.year},{parsed.month},{parsed.day}"


def _flight_number(value: str | int) -> str:
    text = str(value).strip().upper()
    if text.startswith("AA"):
        text = text[2:]
    if not text.isdigit() or not 1 <= len(text) <= 4:
        raise ValueError("flight_number must be 1-4 digits, optionally prefixed with AA")
    return text


def _find_flight_payload(value: Any) -> dict[str, Any] | None:
    if isinstance(value, list):
        for item in value:
            result = _find_flight_payload(item)
            if result is not None:
                return result
        return None
    if not isinstance(value, dict):
        return None

    keys = {str(key).lower() for key in value}
    identity_keys = {
        "flightnumber",
        "operatingflightnumber",
        "flightstatus",
        "status",
    }
    movement_keys = {
        "departureairport",
        "arrivalairport",
        "departuredate",
        "arrivaldate",
        "gate",
    }
    if keys & identity_keys and keys & movement_keys:
        return value
    for child in value.values():
        result = _find_flight_payload(child)
        if result is not None:
            return result
    return None


def _embedded_payloads(html: str) -> dict[str, Any] | None:
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script"):
        text = script.string or script.get_text()
        text = text.strip()
        if not text or not text.startswith(("{", "[")):
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        result = _find_flight_payload(payload)
        if result is not None:
            return result
    return None


def _text_status(html: str) -> dict[str, Any] | None:
    soup = BeautifulSoup(html, "html.parser")
    text = " ".join(soup.stripped_strings)
    upper = text.upper()
    if "FLIGHT STATUS" not in upper and "FLIGHT NUMBER" not in upper:
        return None

    def label_value(label: str) -> str:
        element = soup.find(string=lambda value: value and value.strip().lower() == label.lower())
        if element is None:
            return ""
        parent = element.parent
        sibling = parent.find_next_sibling() if parent else None
        return sibling.get_text(" ", strip=True) if sibling else ""

    return {
        "status": label_value("Status"),
        "departure": {
            "airport": label_value("Departure"),
            "gate": label_value("Departure gate"),
            "terminal": label_value("Departure terminal"),
            "scheduled": label_value("Scheduled"),
            "estimated": label_value("Estimated"),
        },
        "arrival": {
            "airport": label_value("Arrival"),
            "gate": label_value("Arrival gate"),
            "terminal": label_value("Arrival terminal"),
            "scheduled": label_value("Scheduled"),
            "estimated": label_value("Estimated"),
        },
    }


def flight_status(
    flight_number: str | int,
    flight_date: str | date | datetime,
    proxy_url: str = "",
    timeout: int | float = 60,
) -> dict[str, Any]:
    """Return American Airlines status for a flight number and date.

    Args:
        flight_number: Flight number with or without the ``AA`` prefix.
        flight_date: Flight date as ``YYYY-MM-DD`` or a date/datetime value.
        proxy_url: Optional proxy URL.
        timeout: Request timeout in seconds.
    """
    number = _flight_number(flight_number)
    parsed_date, aa_date = _flight_date(flight_date)
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    search_value = f"AA|{number}|{aa_date}"
    detail_url = (
        "https://www.aa.com/travelInformation/flights/status/detail?search="
        f"{quote(search_value, safe='|')}&ref=search"
    )

    with requests.Session(impersonate="chrome") as session:
        landing = session.get(
            "https://www.aa.com/travelInformation/flights/status",
            headers=HEADERS,
            proxies=proxies,
            timeout=timeout,
        )
        landing.raise_for_status()
        response = session.get(
            detail_url,
            headers={**HEADERS, "Referer": landing.url},
            proxies=proxies,
            timeout=timeout,
        )
        api_response = session.post(
            "https://www.aa.com/flightinfo/v1.2/",
            json=[
                {
                    "airlineCode": "AA",
                    "destAirportCode": "",
                    "flightNumber": number,
                    "fltOrgDate": parsed_date.isoformat(),
                    "orgAirportCode": "",
                }
            ],
            headers={
                "Accept": "application/json",
                "Client-Details": "aa-ct-aacom/flifoui",
                "Content-Type": "application/json",
                "Locale": "en_US",
                "Referer": detail_url,
            },
            proxies=proxies,
            timeout=timeout,
        )

    if response.status_code == 500 or response.url.endswith("/error/system-trouble"):
        raise FlightStatusError(
            "American Airlines flight-status service returned its system-error page"
        )
    response.raise_for_status()
    if api_response.status_code == 200:
        try:
            api_payload = api_response.json()
        except ValueError:
            api_payload = {}
        flights = api_payload.get("flights")
        if isinstance(flights, list) and flights:
            flight = flights[0]
            flight.setdefault("flight_number", f"AA{number}")
            flight.setdefault("date", parsed_date.isoformat())
            return flight
    payload = _embedded_payloads(response.text)
    if payload is not None:
        payload.setdefault("flight_number", f"AA{number}")
        payload.setdefault("date", parsed_date.isoformat())
        return payload
    text_payload = _text_status(response.text)
    if text_payload is not None:
        text_payload["flight_number"] = f"AA{number}"
        text_payload["date"] = parsed_date.isoformat()
        return text_payload
    raise FlightStatusError("Unable to find flight status in the American Airlines response")
