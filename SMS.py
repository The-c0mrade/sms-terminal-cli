#!/usr/bin/env python3


import base64
import getpass
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.utils import parsedate_to_datetime


API_BASE = "https://kushasms.com"
TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"
TIMEOUT_SECONDS = 20
MAX_MESSAGE_LENGTH = 2000


class SmsError(Exception):
    """An API or connection error that is safe to show in the terminal."""


def normalize_mobile(value):
    """Return a Kusha-compatible Nepali mobile number or None."""
    digits = re.sub(r"[\s-]", "", value)
    if digits.startswith("+"):
        digits = digits[1:]
    if re.fullmatch(r"98\d{8}", digits):
        return "977" + digits
    if re.fullmatch(r"97798\d{8}", digits):
        return digits
    return None


def request_api(token, endpoint, method="GET", body=None, idempotency_key=None):
    """Make one Kusha API request. Never retries SMS sends automatically."""
    headers = {
        "auth-token": token,
        "Accept": "application/json",
        "User-Agent": "SMS-Terminal/1.0",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key

    request = urllib.request.Request(
        API_BASE + endpoint,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response_text = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        try:
            response_text = error.read().decode("utf-8")
            payload = json.loads(response_text)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SmsError(
                "Provider returned HTTP {}. Check your account and try again."
                .format(error.code)
            ) from None
        if not isinstance(payload, dict):
            raise SmsError(
                "Provider returned HTTP {} with an unexpected response."
                .format(error.code)
            ) from None
        message = payload.get(
            "message",
            "Provider returned HTTP {}.".format(error.code),
        )
        raise SmsError(str(message))
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, TimeoutError):
            raise SmsError(
                "Request timed out. Check the delivery report before retrying "
                "a send to avoid duplicate messages."
            ) from None
        raise SmsError(
            "Could not reach Kusha SMS. Check your internet connection."
        ) from None
    else:
        try:
            payload = json.loads(response_text)
        except json.JSONDecodeError:
            raise SmsError("Provider returned an unreadable response.") from None

    if not isinstance(payload, dict):
        raise SmsError("Provider returned an unexpected response.")
    if payload.get("error") is True:
        message = payload.get("message", "The provider rejected the request.")
        raise SmsError(str(message))
    return payload


def request_twilio(config, endpoint, method="GET", form=None, query=None):
    """Call the Twilio REST API using its account SID and auth token."""
    url = "{}/Accounts/{}/{}".format(
        TWILIO_API_BASE,
        config["account_sid"],
        endpoint.lstrip("/"),
    )
    if query:
        url += "?" + urllib.parse.urlencode(query)
    auth_value = "{}:{}".format(
        config["account_sid"], config["auth_token"]
    ).encode("ascii")
    headers = {
        "Authorization": "Basic {}".format(
            base64.b64encode(auth_value).decode("ascii")
        ),
        "Accept": "application/json",
        "User-Agent": "SMS-Terminal/1.0",
    }
    data = None
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(form).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response_text = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SmsError(
                "Twilio returned HTTP {}. Check the credentials and account."
                .format(error.code)
            ) from None
        if not isinstance(payload, dict):
            raise SmsError(
                "Twilio returned HTTP {} with an unexpected response."
                .format(error.code)
            ) from None
        message = payload.get("message", "Twilio returned HTTP {}.".format(error.code))
        raise SmsError(str(message))
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, TimeoutError):
            raise SmsError(
                "Twilio request timed out. Check the message report before "
                "retrying a send."
            ) from None
        raise SmsError("Could not reach Twilio. Check your internet connection.") from None
    try:
        payload = json.loads(response_text)
    except json.JSONDecodeError:
        raise SmsError("Twilio returned an unreadable response.") from None
    if not isinstance(payload, dict):
        raise SmsError("Twilio returned an unexpected response.")
    if payload.get("code") and payload.get("message"):
        raise SmsError(str(payload["message"]))
    return payload


def request_json(url, method="GET", headers=None, body=None, form=None):
    """Make a bounded JSON HTTP request for documented provider APIs."""
    request_headers = {
        "Accept": "application/json",
        "User-Agent": "SMS-Terminal/1.0",
    }
    request_headers.update(headers or {})
    data = None
    if body is not None:
        request_headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    elif form is not None:
        request_headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(form).encode("utf-8")

    request = urllib.request.Request(
        url, data=data, headers=request_headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response_text = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SmsError(
                "Provider returned HTTP {}. Check the credentials and account."
                .format(error.code)
            ) from None
        if not isinstance(payload, dict):
            raise SmsError(
                "Provider returned HTTP {} with an unexpected response."
                .format(error.code)
            ) from None
        message = payload.get("message") or payload.get("error") or (
            "Provider returned HTTP {}.".format(error.code)
        )
        raise SmsError(str(message))
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, TimeoutError):
            raise SmsError(
                "Provider request timed out. Check its report before retrying "
                "a send."
            ) from None
        raise SmsError(
            "Could not reach the provider. Check your internet connection."
        ) from None
    try:
        payload = json.loads(response_text)
    except json.JSONDecodeError:
        raise SmsError("Provider returned an unreadable response.") from None
    if not isinstance(payload, (dict, list)):
        raise SmsError("Provider returned an unexpected response.")
    if isinstance(payload, dict) and (
        payload.get("error") is True
        or payload.get("success") is False
        or payload.get("Success") is False
    ):
        message = (
            payload.get("message")
            or payload.get("Description")
            or payload.get("error")
            or "Provider rejected the request."
        )
        raise SmsError(str(message))
    return payload


def provider_request(config, url, method="GET", body=None, form=None, query=None):
    """Apply provider-specific authentication to a fixed official endpoint."""
    headers = {"Accept": "application/json"}
    name = config["name"]
    if name == "plivo":
        credentials = "{}:{}".format(
            config["auth_id"], config["auth_token"]
        ).encode("ascii")
        headers["Authorization"] = "Basic {}".format(
            base64.b64encode(credentials).decode("ascii")
        )
    elif name == "vonage":
        credentials = "{}:{}".format(
            config["api_key"], config["api_secret"]
        ).encode("ascii")
        headers["Authorization"] = "Basic {}".format(
            base64.b64encode(credentials).decode("ascii")
        )
    elif name == "reach":
        headers["username"] = config["username"]
        headers["password"] = config["password"]
    elif name == "telnyx":
        headers["Authorization"] = "Bearer {}".format(config["api_key"])
    elif name in ("d7", "textedly", "simpletexting"):
        headers["Authorization"] = "Bearer {}".format(config["api_key"])

    if query:
        separator = "&" if "?" in url else "?"
        url += separator + urllib.parse.urlencode(query)
    if name == "mavorion":
        separator = "&" if "?" in url else "?"
        url += separator + urllib.parse.urlencode({"token": config["token"]})
    elif name in ("semaphore", "springedge"):
        key_name = "apikey"
        if form is not None:
            form = dict(form)
            form[key_name] = config["api_key"]
        elif body is not None:
            body = dict(body)
            body[key_name] = config["api_key"]
        else:
            separator = "&" if "?" in url else "?"
            url += separator + urllib.parse.urlencode(
                {key_name: config["api_key"]}
            )
    payload = request_json(
        url, method=method, headers=headers, body=body, form=form
    )
    if name == "simpletexting" and (
        not isinstance(payload, dict) or payload.get("code") != 1
    ):
        message = payload.get("message") if isinstance(payload, dict) else None
        raise SmsError(str(message or "SimpleTexting rejected the request."))
    return payload


def validate_vonage_send_response(payload):
    """Raise for message-level errors returned in Vonage's HTTP 200 response."""
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(messages, list) or not messages:
        raise SmsError("Vonage response did not include message status details.")

    failures = []
    for message in messages:
        if not isinstance(message, dict):
            failures.append("Vonage returned an unreadable message status.")
            continue
        status = message.get("status")
        if str(status) != "0":
            error = message.get("error-text") or message.get("error_text")
            failures.append(
                str(error or "Vonage rejected the message (status {}).".format(status))
            )
    if failures:
        raise SmsError("Vonage rejected the SMS: {}".format("; ".join(failures)))


def read_twilio_messages(config, recipient=None, start_date=None, end_date=None):
    """Read Twilio message pages without trusting provider-supplied URLs."""
    endpoint = "Messages.json"
    expected_path = "/2010-04-01/Accounts/{}/{}".format(
        config["account_sid"], endpoint
    )
    query = {"PageSize": 1000}
    if recipient:
        query["To"] = recipient
    if start_date and start_date == end_date:
        query["DateSent"] = start_date

    messages = []
    seen_pages = set()
    while True:
        payload = request_twilio(config, endpoint, query=query)
        page_messages = payload.get("messages")
        if not isinstance(page_messages, list):
            raise SmsError("Twilio report response did not contain a message list.")
        messages.extend(page_messages)

        next_uri = payload.get("next_page_uri")
        if not next_uri:
            return messages
        if not isinstance(next_uri, str):
            raise SmsError("Twilio returned an invalid pagination link.")
        parsed = urllib.parse.urlsplit(next_uri)
        if parsed.netloc and parsed.netloc != "api.twilio.com":
            raise SmsError("Twilio returned a pagination link for an unexpected host.")
        if parsed.path != expected_path:
            raise SmsError("Twilio returned a pagination link for an unexpected endpoint.")

        next_query = urllib.parse.parse_qs(parsed.query)
        next_query = {key: values[-1] for key, values in next_query.items() if values}
        page_key = (parsed.path, tuple(sorted(next_query.items())))
        if not next_query or page_key in seen_pages:
            raise SmsError("Twilio returned an invalid or repeated pagination link.")
        seen_pages.add(page_key)
        query = next_query


def read_token():
    token = os.environ.get("KUSHA_API_TOKEN", "").strip()
    if not token:
        print("API token is not set in KUSHA_API_TOKEN.")
        token = getpass.getpass("Enter Kusha API token (hidden): ").strip()
    if not token:
        raise SmsError("An API token is required.")
    if not token.isascii():
        raise SmsError(
            "The API token contains non-ASCII characters. Enter the actual "
            "token from the Kusha dashboard, without an ellipsis or placeholder."
        )
    return token


def read_provider():
    print("\nSelect an SMS provider")
    print("  1) Kusha SMS")
    print("  2) Twilio")
    print("  3) Plivo")
    print("  4) Vonage SMS")
    print("  5) Mavorion")
    print("  6) Reach Interactive")
    print("  7) Semaphore (Philippines)")
    print("  8) Spring Edge (India)")
    print("  9) Telnyx")
    print(" 10) Textedly")
    print(" 11) SimpleTexting")
    print(" 12) D7 Networks")
    print("  0) Exit")
    choice = input("Provider [1]: ").strip() or "1"
    if choice == "0":
        return None
    if choice == "1":
        return {"name": "kusha", "token": read_token()}
    if choice == "3":
        auth_id = input("Plivo Auth ID: ").strip()
        auth_token = getpass.getpass("Plivo Auth Token (hidden): ").strip()
        sender = input("Plivo sender number (E.164): ").strip()
        if not auth_id or not auth_token or not normalize_e164(sender):
            raise SmsError("Plivo requires Auth ID, Auth Token, and an E.164 sender.")
        if not auth_token.isascii():
            raise SmsError("Plivo Auth Token must contain only ASCII characters.")
        return {
            "name": "plivo",
            "auth_id": auth_id,
            "auth_token": auth_token,
            "sender": sender,
        }
    if choice == "4":
        api_key = input("Vonage API key: ").strip()
        api_secret = getpass.getpass("Vonage API secret (hidden): ").strip()
        sender = input("Vonage sender ID or number: ").strip()
        if not api_key or not api_secret or not sender:
            raise SmsError("Vonage requires API key, API secret, and sender ID.")
        if not api_key.isascii() or not api_secret.isascii():
            raise SmsError("Vonage API credentials must contain only ASCII characters.")
        return {
            "name": "vonage",
            "api_key": api_key,
            "api_secret": api_secret,
            "sender": sender,
        }
    if choice == "5":
        token = getpass.getpass("Mavorion API token (hidden): ").strip()
        if not token or not token.isascii():
            raise SmsError("Enter a valid ASCII Mavorion API token.")
        sender = input("Mavorion sender (optional, Enter to skip): ").strip()
        return {"name": "mavorion", "token": token, "sender": sender}
    if choice == "6":
        username = input("Reach Interactive username: ").strip()
        password = getpass.getpass("Reach Interactive password (hidden): ").strip()
        sender = input("Reach sender ID: ").strip()
        if not username or not password or not sender:
            raise SmsError("Reach Interactive requires username, password, and sender ID.")
        return {
            "name": "reach",
            "username": username,
            "password": password,
            "sender": sender,
        }
    if choice == "7":
        api_key = getpass.getpass("Semaphore API key (hidden): ").strip()
        sender = input("Registered Semaphore sender name (optional): ").strip()
        if not api_key:
            raise SmsError("A Semaphore API key is required.")
        return {"name": "semaphore", "api_key": api_key, "sender": sender}
    if choice == "8":
        api_key = getpass.getpass("Spring Edge API key (hidden): ").strip()
        sender = input("Approved 6-character Sender ID: ").strip()
        entity_id = input("DLT Entity ID (if assigned, otherwise Enter): ").strip()
        template_id = input("DLT Template ID (if assigned, otherwise Enter): ").strip()
        if not api_key or not sender:
            raise SmsError("Spring Edge requires an API key and approved sender ID.")
        return {
            "name": "springedge",
            "api_key": api_key,
            "sender": sender,
            "entity_id": entity_id,
            "template_id": template_id,
        }
    if choice == "9":
        api_key = getpass.getpass("Telnyx API key (hidden): ").strip()
        sender = input("Telnyx sender number (E.164): ").strip()
        profile_id = input("Telnyx Messaging Profile ID: ").strip()
        if not api_key or not normalize_e164(sender) or not profile_id:
            raise SmsError(
                "Telnyx requires API key, E.164 sender number, and Messaging Profile ID."
            )
        return {
            "name": "telnyx",
            "api_key": api_key,
            "sender": sender,
            "profile_id": profile_id,
        }
    if choice == "10":
        api_key = getpass.getpass("Textedly API key (hidden; paid API access): ").strip()
        if not api_key:
            raise SmsError("A Textedly API key is required.")
        return {"name": "textedly", "api_key": api_key}
    if choice == "11":
        api_key = getpass.getpass(
            "SimpleTexting API token (hidden; API access requires approval): "
        ).strip()
        if not api_key:
            raise SmsError("A SimpleTexting API token is required.")
        return {"name": "simpletexting", "api_key": api_key}
    if choice == "12":
        api_key = getpass.getpass("D7 API token (hidden): ").strip()
        originator = input("Registered D7 sender ID: ").strip()
        if not api_key or not originator:
            raise SmsError("D7 requires an API token and registered sender ID.")
        return {"name": "d7", "api_key": api_key, "sender": originator}
    if choice != "2":
        raise SmsError("Choose a listed provider or 0 to exit.")

    account_sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
    if not account_sid:
        account_sid = input("Twilio Account SID: ").strip()
    if not re.fullmatch(r"AC[0-9a-fA-F]{32}", account_sid):
        raise SmsError("Twilio Account SID must start with AC and contain 32 hex digits.")

    auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    if not auth_token:
        auth_token = getpass.getpass("Twilio Auth Token (hidden): ").strip()
    if not auth_token:
        raise SmsError("A Twilio Auth Token is required.")
    if not auth_token.isascii():
        raise SmsError("Twilio Auth Token must contain only ASCII characters.")

    sender = os.environ.get("TWILIO_SENDER", "").strip()
    if not sender:
        sender = input("Twilio sender number or Messaging Service SID: ").strip()
    if not sender:
        raise SmsError("A Twilio sender number or Messaging Service SID is required.")
    if sender.startswith("MG") and not re.fullmatch(r"MG[0-9a-fA-F]{32}", sender):
        raise SmsError("Messaging Service SID must start with MG and contain 32 hex digits.")
    return {
        "name": "twilio",
        "account_sid": account_sid,
        "auth_token": auth_token,
        "sender": sender,
    }


def normalize_e164(value):
    """Normalize an international number to E.164 when possible."""
    digits = re.sub(r"[\s().-]", "", value)
    if not digits.startswith("+"):
        return None
    if re.fullmatch(r"\+[1-9]\d{6,14}", digits):
        return digits
    return None


def valid_provider_number(provider_name, mobile):
    """Apply the documented recipient format for region-limited APIs."""
    patterns = {
        "semaphore": r"\+639\d{9}",
        "springedge": r"\+91[6-9]\d{9}",
        "simpletexting": r"\+1[2-9]\d{2}[2-9]\d{6}",
    }
    pattern = patterns.get(provider_name)
    return pattern is None or re.fullmatch(pattern, mobile) is not None


def estimate_credits(message):
    """Estimate SMS segments using GSM-7 and UCS-2 segment sizes."""
    gsm_basic = (
        "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ"
        " !\"#¤%&'()*+,-./0123456789:;<=>?"
        "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
        "abcdefghijklmnopqrstuvwxyzäöñüà"
    )
    gsm_extension = "^{}\\[~]|€"
    if any(character not in gsm_basic + gsm_extension for character in message):
        return 1 if len(message) <= 70 else (len(message) + 66) // 67
    units = sum(2 if character in gsm_extension else 1 for character in message)
    return 1 if units <= 160 else (units + 152) // 153


def print_rule(character="-", width=68):
    print(character * width)


def provider_label(name):
    return {
        "kusha": "Kusha SMS",
        "twilio": "Twilio",
        "plivo": "Plivo",
        "vonage": "Vonage SMS",
        "mavorion": "Mavorion",
        "reach": "Reach Interactive",
        "semaphore": "Semaphore",
        "springedge": "Spring Edge",
        "telnyx": "Telnyx",
        "textedly": "Textedly",
        "simpletexting": "SimpleTexting",
        "d7": "D7 Networks",
    }.get(name, name)


def print_banner():
    print()
    print_rule("=")
    print("  S S S   M       M   S S S")
    print("  S       M M   M M   S")
    print("  S S S   M   M   M   S S S")
    print("      S   M       M       S")
    print("  S S S   M       M   S S S")
    print()
    print("Developer")
    print("D_c0mrade")
    print_rule("=")


def pause():
    try:
        input("\nPress Enter to return to the menu...")
    except EOFError:
        pass


def print_message_details(entry, heading):
    print("\n{}".format(heading))
    print_rule()
    fields = (
        ("Message ID", entry.get("id") or entry.get("sid") or entry.get("message-id")),
        ("Number", entry.get("mobile") or entry.get("to")),
        ("Status", entry.get("status")),
        (
            "Credits / price",
            entry.get("credit")
            if entry.get("credit") is not None
            else entry.get("price"),
        ),
        ("Network", entry.get("network")),
        ("Currency", entry.get("price_unit")),
        ("Sender ID", entry.get("shortcode") or entry.get("from")),
        ("Sent at", entry.get("sent_on") or entry.get("date_sent") or entry.get("date_created")),
        ("Message", entry.get("text") or entry.get("body")),
        ("Error", entry.get("error_message")),
    )
    for label, value in fields:
        if value is not None and value != "":
            print("{:<12} {}".format(label + ":", value))


def provider_balance(config):
    name = config["name"]
    if name == "plivo":
        payload = provider_request(
            config,
            "https://api.plivo.com/v1/Account/{}/".format(config["auth_id"]),
        )
        return payload.get("cash_credits"), payload.get("currency")
    if name == "vonage":
        payload = provider_request(
            config, "https://rest.nexmo.com/account/get-balance"
        )
        return payload.get("value"), payload.get("currency")
    if name == "mavorion":
        payload = provider_request(
            config, "https://sms.mavorion.com/v2/balance"
        )
        return payload.get("credit"), payload.get("currency")
    if name == "reach":
        payload = provider_request(
            config, "https://api.reach-interactive.com/sms/balance"
        )
        if payload.get("Success") is False or payload.get("Success") == "false":
            raise SmsError(str(payload.get("Description", "Balance check failed.")))
        return payload.get("Balance"), payload.get("Currency")
    if name == "semaphore":
        payload = provider_request(
            config, "https://api.semaphore.co/api/v4/account"
        )
        if isinstance(payload, list):
            payload = payload[0] if payload else {}
        return payload.get("credit_balance", payload.get("credit")), payload.get("currency")
    if name == "springedge":
        payload = provider_request(
            config, "https://web.springedge.com/api/status/credit"
        )
        return (
            payload.get("credit", payload.get("balance")),
            payload.get("currency"),
        )
    if name == "simpletexting":
        payload = provider_request(
            config, "https://app2.simpletexting.com/v1/messaging/check"
        )
        if payload.get("code") != 1:
            raise SmsError(str(payload.get("message", "SimpleTexting check failed.")))
        return payload.get("messagesCount"), "messages"
    if name == "telnyx":
        provider_request(
            config,
            "https://api.telnyx.com/v2/phone_numbers",
            query={"page[size]": 1},
        )
        return None, None
    if name == "textedly":
        provider_request(
            config,
            "https://api.textedly.com/v1/messages",
            query={"limit": 1},
        )
        return None, None
    if name == "d7":
        provider_request(
            config, "https://api.d7networks.com/messages/v1/sms/pricing"
        )
        return None, None
    raise SmsError("Balance verification is not configured for this provider.")


def send_sms(config):
    print("\nCompose SMS")
    print_rule()
    while True:
        try:
            number_input = input("Recipient number: ").strip()
        except EOFError:
            print()
            return
        if config["name"] == "kusha":
            mobile = normalize_mobile(number_input)
        else:
            mobile = normalize_e164(number_input)
        if mobile and valid_provider_number(config["name"], mobile):
            break
        if mobile:
            if config["name"] == "semaphore":
                print("Enter a Philippine mobile number such as +639171234567.")
            elif config["name"] == "springedge":
                print("Enter a 10-digit Indian mobile number after +91, such as +919876543210.")
            elif config["name"] == "simpletexting":
                print("Enter a valid 10-digit US/Canada number after +1, such as +14155552671.")
            else:
                break
        if config["name"] == "kusha":
            print("Enter a Nepali mobile number such as 98XXXXXXXX or +97798XXXXXXXX.")
        else:
            print("Enter an international E.164 number such as +14155552671.")

    try:
        message = input("Message text: ").strip()
    except EOFError:
        print()
        return
    if not message:
        print("Message cannot be empty.")
        return
    if len(message) > MAX_MESSAGE_LENGTH:
        print("Message is too long (maximum {} characters).".format(MAX_MESSAGE_LENGTH))
        return
    print("Recipient: {}".format(mobile))
    if config["name"] == "kusha":
        print("Length: {} characters | Estimated charge: {} credit(s)".format(
            len(message), estimate_credits(message)
        ))
    else:
        print("Length: {} characters".format(len(message)))
    try:
        confirm = input("Send this SMS? [y/N]: ").strip().lower()
    except EOFError:
        print()
        return
    if confirm not in ("y", "yes"):
        print("Send cancelled. No message was submitted.")
        return

    print("\nSubmitting to {}...".format(provider_label(config["name"])))
    try:
        if config["name"] == "kusha":
            request_id = "sms-{}".format(secrets.token_hex(16))
            payload = request_api(
                config["token"],
                "/sms/v4/send-user",
                method="POST",
                body={"to": [mobile], "text": [message]},
                idempotency_key=request_id,
            )
        elif config["name"] == "twilio":
            form = {"To": mobile, "Body": message}
            if config["sender"].startswith("MG"):
                form["MessagingServiceSid"] = config["sender"]
            else:
                form["From"] = config["sender"]
            payload = request_twilio(
                config,
                "Messages.json",
                method="POST",
                form=form,
            )
        elif config["name"] == "plivo":
            payload = provider_request(
                config,
                "https://api.plivo.com/v1/Account/{}/Message/".format(
                    config["auth_id"]
                ),
                method="POST",
                body={"src": config["sender"], "dst": mobile, "text": message},
            )
        elif config["name"] == "vonage":
            form = {
                "from": config["sender"],
                "to": mobile.lstrip("+"),
                "text": message,
            }
            if any(ord(character) > 127 for character in message):
                form["type"] = "unicode"
            payload = provider_request(
                config,
                "https://rest.nexmo.com/sms/json",
                method="POST",
                form=form,
            )
        elif config["name"] == "mavorion":
            sms_body = {
                "message": message,
                "recipients": [{"msisdn": mobile.lstrip("+")}],
            }
            if config["sender"]:
                sms_body["sender"] = config["sender"]
            payload = provider_request(
                config,
                "https://sms.mavorion.com/v2/mtsms/",
                method="POST",
                body=sms_body,
            )
        elif config["name"] == "reach":
            payload = provider_request(
                config,
                "https://api.reach-interactive.com/sms/message",
                method="POST",
                body={
                    "to": mobile.lstrip("+"),
                    "from": config["sender"],
                    "message": message,
                },
            )
        elif config["name"] == "semaphore":
            form = {
                "number": mobile.lstrip("+"),
                "message": message,
            }
            if config["sender"]:
                form["sendername"] = config["sender"]
            payload = provider_request(
                config,
                "https://api.semaphore.co/api/v4/messages",
                method="POST",
                form=form,
            )
        elif config["name"] == "springedge":
            form = {
                "sender": config["sender"],
                "to": mobile.lstrip("+"),
                "message": message,
            }
            if config["entity_id"]:
                form["peid"] = config["entity_id"]
            if config["template_id"]:
                form["templateid"] = config["template_id"]
            payload = provider_request(
                config,
                "https://web.springedge.com/api/web/send/",
                method="POST",
                form=form,
            )
        elif config["name"] == "telnyx":
            payload = provider_request(
                config,
                "https://api.telnyx.com/v2/messages",
                method="POST",
                body={
                    "from": config["sender"],
                    "to": mobile,
                    "text": message,
                    "messaging_profile_id": config["profile_id"],
                },
            )
        elif config["name"] == "textedly":
            payload = provider_request(
                config,
                "https://api.textedly.com/v1/messages",
                method="POST",
                body={"to": mobile, "message": message},
            )
        elif config["name"] == "simpletexting":
            payload = provider_request(
                config,
                "https://app2.simpletexting.com/v1/send",
                method="POST",
                form={"phone": mobile[2:], "message": message},
            )
        elif config["name"] == "d7":
            payload = provider_request(
                config,
                "https://api.d7networks.com/messages/v1/send",
                method="POST",
                body={
                    "messages": [{
                        "originator": config["sender"],
                        "recipients": [mobile],
                        "content": message,
                        "msg_type": "text",
                        "data_coding": "auto",
                    }]
                },
            )
        if config["name"] == "vonage":
            validate_vonage_send_response(payload)
    except SmsError as error:
        print("Send request failed: {}".format(error))
        return

    if config["name"] not in ("kusha", "twilio"):
        print("\nProvider response:")
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        print(
            "\nUse the provider's report/status option when this connector "
            "supports polling; otherwise check the provider dashboard or DLR callback."
        )
        return

    if config["name"] == "twilio":
        print_message_details(payload, "TWILIO RESPONSE")
        if payload.get("status") in ("queued", "accepted", "sending", "sent", "delivered"):
            print("Provider accepted the SMS request. Delivery status may update later.")
        else:
            print("Check the provider status and error details above.")
        print("\nChoose Delivery reports / status to refresh this message later.")
        return

    accepted = []
    rejected = []
    for response in payload.get("responses", []):
        data = response.get("data") or {}
        accepted.extend(data.get("valid") or [])
        rejected.extend(data.get("invalid") or [])

    print("\nProvider response: {}".format(payload.get("message", "Received")))
    for item in accepted:
        print_message_details(item, "ACCEPTED / QUEUED")
        print("Billing: provider accepted this message; credits may be charged now.")
    for item in rejected:
        print_message_details(item, "ABORTED / NOT ACCEPTED")
        print("Billing: aborted messages are not charged.")
    if not accepted and not rejected:
        print("No recipient result was included in the provider response.")
        if payload.get("errors"):
            print(json.dumps(payload["errors"], indent=2, ensure_ascii=False))

    print("\nDelivery status can change after queuing. Choose Reports to check again.")


def show_balance(config):
    if config["name"] == "kusha":
        payload = request_api(config["token"], "/sms/v4/available-credit")
        credit = payload.get("available_credit")
        label = "Spendable credits"
        currency = None
    elif config["name"] == "twilio":
        payload = request_twilio(config, "Balance.json")
        credit = payload.get("balance")
        currency = payload.get("currency")
        label = "Twilio account balance"
    else:
        credit, currency = provider_balance(config)
        label = "{} account balance".format(config["name"].title())
    if credit is None:
        if config["name"] in ("telnyx", "textedly", "d7"):
            print("\n{} credentials verified.".format(
                provider_label(config["name"])
            ))
            print("This connector does not expose an account balance in the verified response.")
            return
        raise SmsError("Provider response did not contain a balance value.")
    print("\n{}: {}{}".format(
        label,
        credit,
        " " + currency if currency else "",
    ))
    print("Checked at: {}".format(datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")))


def read_optional(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        print()
        return ""


def show_provider_status(config):
    name = config["name"]
    if name in ("vonage", "mavorion", "simpletexting"):
        print(
            "\nThis provider's supplied API documentation does not define a "
            "message-status polling endpoint for this connector."
        )
        print("Use the immediate send response or the provider's dashboard/DLR.")
        return

    message_id = read_optional("Provider message ID: ")
    if not message_id:
        print("A message ID is required for this provider's status lookup.")
        return

    if name == "plivo":
        payload = provider_request(
            config,
            "https://api.plivo.com/v1/Account/{}/Message/{}/".format(
                config["auth_id"], urllib.parse.quote(message_id, safe="")
            ),
        )
    elif name == "reach":
        payload = provider_request(
            config,
            "https://api.reach-interactive.com/sms/message/{}".format(
                urllib.parse.quote(message_id, safe="")
            ),
        )
    elif name == "semaphore":
        payload = provider_request(
            config,
            "https://api.semaphore.co/api/v4/messages/{}".format(
                urllib.parse.quote(message_id, safe="")
            ),
        )
    elif name == "springedge":
        payload = provider_request(
            config,
            "https://web.springedge.com/api/status/message",
            query={"messageid": message_id},
        )
    elif name == "telnyx":
        payload = provider_request(
            config,
            "https://api.telnyx.com/v2/messages/{}".format(
                urllib.parse.quote(message_id, safe="")
            ),
        )
    elif name == "textedly":
        payload = provider_request(
            config,
            "https://api.textedly.com/v1/messages/{}".format(
                urllib.parse.quote(message_id, safe="")
            ),
        )
    elif name == "d7":
        payload = provider_request(
            config,
            "https://api.d7networks.com/report/v1/message-log/{}".format(
                urllib.parse.quote(message_id, safe="")
            ),
        )
    else:
        raise SmsError("Status lookup is not configured for this provider.")

    print("\nProvider status response:")
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def show_report(config):
    if config["name"] not in ("kusha", "twilio"):
        show_provider_status(config)
        return

    print("\nDelivery report filters (press Enter to skip)")
    mobile_text = read_optional("Recipient number: ")
    filters = {}
    if mobile_text:
        if config["name"] == "kusha":
            mobile = normalize_mobile(mobile_text)
        else:
            mobile = normalize_e164(mobile_text)
        if not mobile:
            print("Invalid recipient number.")
            return
        if config["name"] == "kusha":
            filters["mobile"] = mobile
        else:
            filters["To"] = mobile

    for field, prompt in (
        ("start_date", "Start date YYYY-MM-DD: "),
        ("end_date", "End date YYYY-MM-DD: "),
    ):
        value = read_optional(prompt)
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                print("Date must use YYYY-MM-DD format.")
                return
            filters[field] = value
    if (filters.get("start_date") and filters.get("end_date")
            and filters["start_date"] > filters["end_date"]):
        print("Start date must not be after end date.")
        return

    if config["name"] == "kusha":
        network = read_optional("Network ntc/ncell/smarttel (optional): ").lower()
        if network:
            if network not in ("ntc", "ncell", "smarttel"):
                print("Choose ntc, ncell, or smarttel.")
                return
            filters["network"] = network

    if config["name"] == "kusha":
        status_prompt = (
            "Status filter (all/queued/submitted/sent/delivered/failed/"
            "cancelled/aborted) [all]: "
        )
    else:
        status_prompt = (
            "Status filter (all/accepted/queued/sending/sent/delivered/"
            "failed/undelivered/canceled) [all]: "
        )
    selected_status = read_optional(status_prompt).lower() or "all"
    if config["name"] == "kusha":
        allowed_statuses = {
            "all", "queued", "submitted", "sent", "delivered",
            "failed", "cancelled", "aborted",
        }
    else:
        allowed_statuses = {
            "all", "accepted", "queued", "sending", "sent",
            "delivered", "failed", "undelivered", "canceled",
        }
    if selected_status not in allowed_statuses:
        print("Unknown status.")
        return

    if config["name"] == "kusha":
        payload = request_api(
            config["token"], "/sms/v4/api-report", method="POST", body=filters
        )
        rows = payload.get("data")
        charged_credits = payload.get("credits", "not provided")
    else:
        print("Searching Twilio message history...")
        rows = read_twilio_messages(
            config,
            recipient=filters.get("To"),
            start_date=filters.get("start_date"),
            end_date=filters.get("end_date"),
        )
        charged_credits = "Twilio prices reported per message"
    if not isinstance(rows, list):
        print("Provider response did not include a report list.")
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    if selected_status != "all":
        rows = [
            row for row in rows
            if str(row.get("status", "")).lower() == selected_status
        ]
    if config["name"] == "twilio":
        date_from = filters.get("start_date")
        date_to = filters.get("end_date")
        if date_from or date_to:
            def within_date_range(row):
                timestamp = row.get("date_sent") or row.get("date_created")
                if not timestamp:
                    return False
                try:
                    message_date = parsedate_to_datetime(timestamp).date().isoformat()
                except (TypeError, ValueError, OverflowError):
                    return False
                return (not date_from or message_date >= date_from) and (
                    not date_to or message_date <= date_to
                )
            rows = [row for row in rows if within_date_range(row)]
    print("\nReport: {} matching message(s) | charged credits: {}".format(
        len(rows), charged_credits
    ))
    if not rows:
        print("No matching messages found.")
        return
    for index, row in enumerate(rows, start=1):
        print_message_details(row, "MESSAGE {}".format(index))


def run():
    print_banner()
    while True:
        try:
            config = read_provider()
        except SmsError as error:
            print("\nCould not set up provider: {}".format(error), file=sys.stderr)
            print("Returning to provider selection.")
            continue
        except EOFError:
            print("\nGoodbye.")
            return 0
        except KeyboardInterrupt:
            print("\nSetup cancelled. Returning to provider selection.")
            continue

        if config is None:
            print("Goodbye.")
            return 0

        try:
            print("\nVerifying {} credentials...".format(
                provider_label(config["name"])
            ))
            show_balance(config)
        except SmsError as error:
            print("\nProvider verification failed: {}".format(error), file=sys.stderr)
            print("No SMS was sent. Returning to provider selection.")
            continue
        except KeyboardInterrupt:
            print("\nVerification cancelled. Returning to provider selection.")
            continue

        print("\nProvider credentials verified.")
        print("\n  1) Send SMS")
        print("  2) Check credit balance")
        print("  3) Delivery reports / status")
        print("  4) Exit")
        while True:
            try:
                choice = input("\nChoose an option [1-4]: ").strip()
            except EOFError:
                print("\nGoodbye.")
                return 0
            except KeyboardInterrupt:
                print("\nReturning to provider selection.")
                break

            if choice == "4":
                print("Returning to provider selection.")
                break

            try:
                if choice == "1":
                    send_sms(config)
                elif choice == "2":
                    show_balance(config)
                elif choice == "3":
                    show_report(config)
                else:
                    print("Choose 1, 2, 3, or 4.")
            except SmsError as error:
                print("\nRequest error: {}".format(error))
            except KeyboardInterrupt:
                print("\nAction cancelled.")
            pause()


if __name__ == "__main__":
    raise SystemExit(run())
