import json


VALID_COMMANDS = {"ADD", "SEARCH", "UPDATE", "DELETE"}


def parse_request(raw_line):
    if not isinstance(raw_line, str) or not raw_line.strip():
        return None, "Empty request."

    try:
        payload = json.loads(raw_line.strip())
    except ValueError as exc:
        return None, f"Malformed JSON request: {exc}"

    if not isinstance(payload, dict):
        return None, "Request must be a JSON object."

    return payload, None


def validate_request(payload):
    if not isinstance(payload, dict):
        return None, "Request must be a JSON object."

    raw_cmd = payload.get("command")
    if not isinstance(raw_cmd, str) or not raw_cmd.strip():
        return None, "Missing or invalid 'command' field."

    command = raw_cmd.strip().upper()
    if command not in VALID_COMMANDS:
        return None, f"Unsupported command '{command}'. Allowed: ADD, SEARCH, UPDATE, DELETE."

    resource_id = payload.get("resource_id")
    if resource_id is not None:
        if isinstance(resource_id, bool):
            return None, "Invalid 'resource_id'."
        resource_id = str(resource_id).strip()
        if not resource_id:
            return None, "Field 'resource_id' cannot be empty."

    data = payload.get("data")
    filters = payload.get("filters")

    if command == "ADD":
        if not resource_id:
            return None, "ADD requires a valid 'resource_id'."
        if not isinstance(data, dict) or not data:
            return None, "ADD requires a non-empty 'data' object."

    elif command == "UPDATE":
        if not resource_id:
            return None, "UPDATE requires a valid 'resource_id'."
        if not isinstance(data, dict) or not data:
            return None, "UPDATE requires a non-empty 'data' object."

    elif command == "DELETE":
        if not resource_id:
            return None, "DELETE requires a valid 'resource_id'."

    elif command == "SEARCH":
        if resource_id is None:
            if not isinstance(filters, dict):
                return None, "SEARCH requires 'resource_id' or a 'filters' object."
        elif filters is not None and not isinstance(filters, dict):
            return None, "Field 'filters' must be a JSON object."

    normalized = {
        "command": command,
        "resource_id": resource_id,
        "data": data,
        "filters": filters,
    }
    return normalized, None


def build_response(status, command=None, resource_id=None, data=None, error=None, code=200):
    response = {
        "status": status,
        "code": code,
    }
    if command is not None:
        response["command"] = command
    if resource_id is not None:
        response["resource_id"] = resource_id
    if data is not None:
        response["data"] = data
    if error is not None:
        response["error"] = error
    return response


def encode_message(payload):
    return (json.dumps(payload) + "\n").encode("utf-8")
