"""Optional Wavelog v1 API integration. Credentials and ADIF generation stay on the server."""

import json
import re
import threading
import unicodedata
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


class WavelogError(Exception):
    def __init__(self, message, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward a key to another URL; configure the final base URL instead.


def callsign(value):
    if not isinstance(value, str):
        raise TypeError("Enter a callsign, not a numeric DMR ID")
    value = value.strip().upper()
    if (
        not re.fullmatch(r"[A-Z0-9]{1,16}(?:/[A-Z0-9]{1,16}){0,2}", value)
        or not 3 <= len(value) <= 32
        or not re.search(r"[A-Z]", value)
        or not re.search(r"[0-9]", value)
    ):
        raise ValueError("Enter a valid callsign, not a numeric DMR ID")
    return value


def utc_time(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Enter valid QSO start and end times in UTC")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError
        return result.astimezone(timezone.utc)
    except ValueError:
        raise ValueError("Enter valid QSO start and end times in UTC") from None


def frequency(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite() or not Decimal("0.001") <= result <= Decimal(100000):
            raise ValueError
        return result
    except (InvalidOperation, ValueError):
        raise ValueError("Enter valid TX and RX frequencies in MHz") from None


def band(freq):
    for low, high, name in (
        (50, 54, "6m"),
        (70, 71, "4m"),
        (144, 148, "2m"),
        (222, 225, "1.25m"),
        (420, 450, "70cm"),
        (902, 928, "33cm"),
        (1240, 1300, "23cm"),
        (2300, 2450, "13cm"),
    ):
        if low <= freq <= high:
            return name
    raise ValueError("Frequency is outside the supported amateur radio bands")


def adif_record(data, own_call=None):
    if not isinstance(data, dict):
        raise TypeError("Expected QSO fields")
    if data.get("confirmed") is not True:
        raise ValueError("Confirm that this was a completed two-way QSO")
    call = callsign(data.get("callsign"))
    if isinstance(own_call, str) and own_call.upper() in call.split("/"):
        raise ValueError("Select the other station, not your own callsign")
    start, end = utc_time(data.get("time_on")), utc_time(data.get("time_off"))
    if end < start or (end - start).total_seconds() > 86400:
        raise ValueError("QSO end must follow start, within 24 hours")
    tx, rx = frequency(data.get("tx_frequency")), frequency(data.get("rx_frequency"))
    path = data.get("prop_mode", "INTERNET")
    if path not in ("INTERNET", "RPT", "LOS", ""):
        raise ValueError("Choose a supported QSO path")
    fields = {
        "CALL": call,
        "MODE": "DIGITALVOICE",
        "SUBMODE": "DMR",
        "BAND": band(tx),
        "BAND_RX": band(rx),
        "FREQ": format(tx, ".6f"),
        "FREQ_RX": format(rx, ".6f"),
        "QSO_DATE": start.strftime("%Y%m%d"),
        "TIME_ON": start.strftime("%H%M%S"),
        "QSO_DATE_OFF": end.strftime("%Y%m%d"),
        "TIME_OFF": end.strftime("%H%M%S"),
    }
    if path:
        fields["PROP_MODE"] = path
    for key in ("rst_sent", "rst_rcvd"):
        value = data.get(key, "")
        if not isinstance(value, str) or (value and not re.fullmatch(r"[1-5][1-9]", value)):
            raise ValueError("Voice reports must be two digits, e.g. 59, or left blank")
        if value:
            fields[key.upper()] = value
    comment = data.get("comment", "")
    if not isinstance(comment, str) or len(comment) > 1000 or any(c in comment for c in "<>\x00"):
        raise ValueError("Comment must be at most 1000 characters without angle brackets")
    if comment:
        fields["COMMENT"] = (
            unicodedata.normalize("NFKD", comment).encode("ascii", "ignore").decode()
        )
        if not comment.isascii():
            fields["COMMENT_INTL"] = comment
    return "".join(f"<{key}:{len(value)}>{value}" for key, value in fields.items()) + "<EOR>"


class Wavelog:
    def __init__(self, config):
        self.config = config
        self.enabled = bool(config.wavelog_url and config.wavelog_api_key)
        self.opener = build_opener(NoRedirect())
        self.lock = threading.Lock()
        self.requests = OrderedDict()  # Bounded replay protection, including uncertain submissions.

    def _request(self, endpoint, payload=None):
        url = self.config.wavelog_url.rstrip("/") + "/api/" + endpoint
        request = Request(
            url,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=10) as response:
                raw = response.read(1048577)
            if len(raw) > 1048576:
                raise ValueError
            return json.loads(raw)
        except HTTPError as exc:
            if exc.fp is not None:
                exc.close()
            if exc.code in (401, 403):
                message = "Wavelog denied access. Check the API key, write permission and station profile."
            elif 300 <= exc.code < 400:
                message = "Wavelog redirected the request. Configure its final base URL."
            else:
                message = "Wavelog rejected the request. Check the station profile and QSO data."
            raise WavelogError(message, uncertain=payload is not None and exc.code >= 500) from None
        except (URLError, OSError, HTTPException, ValueError, UnicodeError, RecursionError):
            raise WavelogError(
                "Wavelog could not be reached or returned an invalid response.",
                uncertain=payload is not None,
            ) from None

    def stations(self):
        if self.config.wavelog_station_id:
            station_id = self.config.wavelog_station_id
            return [{"id": station_id, "name": f"Station profile {station_id}", "active": True}]
        rows = self._request("station_info/" + quote(self.config.wavelog_api_key, safe=""))
        if not isinstance(rows, list):
            raise WavelogError(
                "Could not load station profiles. Check the Wavelog URL and API key."
            )
        stations = []
        for row in rows[:100]:
            if not isinstance(row, dict) or not re.fullmatch(
                r"[0-9]{1,10}", str(row.get("station_id", ""))
            ):
                continue
            station_id = int(row["station_id"])
            if not 1 <= station_id <= 2147483647:
                continue
            name = row.get("station_profile_name")
            name = name[:160] if isinstance(name, str) else f"Station profile {station_id}"
            name = name.replace(self.config.wavelog_api_key, "[redacted]")
            stations.append(
                {
                    "id": station_id,
                    "name": name,
                    "active": row.get("station_active") in ("1", 1, True),
                }
            )
        return stations

    def log(self, data, own_call=None):
        record = adif_record(data, own_call)
        station = data.get("station_id")
        if (
            isinstance(station, bool)
            or not isinstance(station, (str, int))
            or not re.fullmatch(r"[0-9]{1,10}", str(station))
        ):
            raise ValueError("Choose a Wavelog station profile")
        station = int(station)
        if not 1 <= station <= 2147483647:
            raise ValueError("Choose a Wavelog station profile")
        if self.config.wavelog_station_id and station != self.config.wavelog_station_id:
            raise ValueError("Use the configured Wavelog station profile")
        request_id = data.get("request_id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9-]{16,64}", request_id):
            raise ValueError("Reopen the QSO dialog before saving")
        if not self.lock.acquire(blocking=False):
            raise WavelogError("A QSO is already being submitted. Please wait.")
        try:
            previous = self.requests.get(request_id)
            if previous == "saved":
                return {"status": "saved", "duplicate": True}
            if previous == "uncertain":
                raise WavelogError("The result of this request is unknown.", uncertain=True)
            try:
                response = self._request(
                    "qso",
                    {
                        "key": self.config.wavelog_api_key,
                        "station_profile_id": str(station),
                        "type": "adif",
                        "string": record,
                    },
                )
            except WavelogError as exc:
                if exc.uncertain:
                    self._remember(request_id, "uncertain")
                raise
            if not isinstance(response, dict) or response.get("status") != "created":
                self._remember(request_id, "uncertain")
                raise WavelogError(
                    "Wavelog did not confirm the QSO. Check its logbook before retrying.",
                    uncertain=True,
                )
            if response.get("adif_errors", 0) != 0 or response.get("adif_count", 1) != 1:
                self._remember(request_id, "uncertain")
                raise WavelogError("Wavelog did not confirm exactly one QSO.", uncertain=True)
            self._remember(request_id, "saved")
            return {"status": "saved"}
        finally:
            self.lock.release()

    def _remember(self, request_id, status):
        self.requests[request_id] = status
        while len(self.requests) > 256:
            self.requests.popitem(last=False)
