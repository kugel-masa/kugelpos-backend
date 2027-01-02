"""
Logging utility functions for masking sensitive information and for keeping
logged request/response bodies bounded.

Two independent questions are answered here, and they are deliberately kept
apart rather than folded together:

- **Secrecy** (issue #211): what must never be written to a log sink at all.
  ``mask_sensitive_data`` replaces the value and keeps the key, so the log
  still records that a field was supplied.
- **Size** (issue #155): what is too bulky to be worth storing.
  ``sanitize_log_body`` drops the field and leaves a marker.

A field can need one, the other, or both, and neither answer implies the
other - a PIN is four characters and a signed snapshot is not a secret.
"""

import json
from typing import Any, Dict, Optional


def mask_api_key(api_key: Optional[str]) -> str:
    """
    Mask API key for safe logging.

    Args:
        api_key: The API key to mask

    Returns:
        Masked API key string

    Examples:
        - None or empty -> "****"
        - Short key (<=8 chars) -> "****"
        - Long key -> "sk_l...5678" (first 4...last 4)
    """
    if not api_key:
        return "****"

    key_length = len(api_key)

    if key_length <= 8:
        return "****"

    # For longer keys, show first 4 and last 4 characters
    return f"{api_key[:4]}...{api_key[-4:]}"


def mask_dict_api_key(data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Mask api_key field in dictionary for safe logging.

    Only the top-level keys "api_key" / "API_KEY" are masked; nested
    dictionaries are not traversed (this is a shallow copy). All current
    callers pass flat documents from MongoDB, so this is sufficient.

    Args:
        data: Dictionary that may contain api_key field, or None

    Returns:
        Dictionary with masked api_key (original dict is not modified),
        or None if input was None/empty.
    """
    if not data:
        return data

    # Create a copy to avoid modifying the original
    masked_data = data.copy()

    # Mask api_key field if it exists
    if "api_key" in masked_data:
        masked_data["api_key"] = mask_api_key(masked_data["api_key"])

    # Also check for API_KEY (uppercase variant)
    if "API_KEY" in masked_data:
        masked_data["API_KEY"] = mask_api_key(masked_data["API_KEY"])

    return masked_data


# ---------------------------------------------------------------------------
# Credential masking (issue #211)
# ---------------------------------------------------------------------------

# Field names whose value must never be written to a log sink, compared after
# normalisation (see `_normalize_key`) so that `pin_code`, `pinCode` and
# `PIN_CODE` are all covered. Both spellings really do occur: request and
# response bodies are lowerCamelCase (`BaseSchemaModel` sets
# `alias_generator=to_lower_camel`) while the Python schemas and the MongoDB
# documents are snake_case.
#
# `pin` is here because the staff master carries it in plain text, in requests
# (`BaseStaffCreateRequest`) and in responses (`BaseStaffResponse`) alike, and
# `password` because `UserAccount` is a plaintext password that is hashed only
# after the request log has already recorded the body.
_SECRET_FIELD_NAMES = frozenset(
    {
        "pin",
        "pincode",
        "staffpin",
        "password",
        "newpassword",
        "oldpassword",
        "currentpassword",
        "hashedpassword",
        "token",
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "secret",
        "clientsecret",
        "secretkey",
        "accesskey",
        "cardno",
        "cardnumber",
        "pan",
        "maskedpan",
        # A hash of a credential is still credential material - bcrypt output is
        # offline-crackable, which is why issue #214 kept `hashed_password` out
        # of the register log. Normalization is exact-match, so "secret" in this
        # set does not cover "secret_hash" (a field name that can hold bcrypt
        # output); each hashed spelling has to be named.
        "secrethash",
        "hashedsecret",
        "passwordhash",
        "pinhash",
        "hashedpin",
        "apikeyhash",
        "hashedapikey",
        # HTTP header names, for call sites that log a whole header mapping
        # (an "Authorization: Bearer <jwt>" value is the credential itself).
        "authorization",
        "xapikey",
        "daprapitoken",
    }
)

# Masked to first4...last4 rather than blanked: the partial form is what the
# existing troubleshooting workflow reads, and `mask_dict_api_key` already
# established it.
_PARTIAL_MASK_FIELD_NAMES = frozenset({"apikey"})

# Fields that are credential CONTAINERS: every value beneath them is masked
# regardless of key name. A name-based set cannot cover a field whose schema
# accepts arbitrary string keys - a caller can put the secret under `cardN0`
# or `pinCod` and the name never matches. It does not have to be deliberate
# either: the request logger records the body BEFORE FastAPI validates it, so
# a misspelled key that the schema would have rejected with a 422 is still
# written to both sinks in full.
#
# A payment terminal's result is one too (issue #207): the terminal decides what
# it holds, and a card number can be among it. An answer gives it as paymentDetail.
_CREDENTIAL_CONTAINER_FIELD_NAMES = frozenset({"credentials", "credential", "externalpaymentdetail", "paymentdetail"})


# Nesting depth past which masking stops descending. The sanitizer below caps
# itself at the same depth and says why - "the cap keeps a hostile payload from
# turning the middleware into a RecursionError" - and masking, which runs in
# front of it, needs the cap for the same reason and one more: it also runs in
# the 422 handler, on the value that was rejected. Without it a body nested
# deeper than the interpreter's recursion limit turns a validation error into a
# 500, which a client can do at will.
#
# Unlike the sanitizer, what lies past the cap is REPLACED rather than kept.
# The sanitizer may return a value it did not walk because its question is
# size; this function's question is whether the value is safe to write down,
# and it has not looked.
_MAX_MASK_DEPTH = 32
_DEPTH_CAPPED = "<depth capped>"


def _normalize_key(key: Any) -> str:
    """Fold a field name to its comparison form (lowercase, no separators).

    A dotted MongoDB path is judged by its last segment, so `staff.pin` or
    `variants.$.api_key` is recognised as the field it names (#316).
    """
    if not isinstance(key, str):
        return ""
    return key.rsplit(".", 1)[-1].replace("_", "").replace("-", "").lower()


def mask_sensitive_data(data: Any, depth: int = 0) -> Any:
    """
    Recursively mask credential fields in an arbitrarily shaped JSON value.

    Applied by the request-log middleware to request and response bodies before
    they reach either sink, and by the call sites that log a whole document or
    header mapping. Unlike `mask_dict_api_key` this traverses nested
    dictionaries and lists, because a request body is arbitrary JSON rather
    than a flat MongoDB document.

    The key is always kept and only the value is replaced, so the log still
    records the shape of what arrived. A `None` value for a secret field stays
    `None` for the same reason: it distinguishes "no PIN was supplied" from "a
    PIN was supplied", which reveals nothing and misrepresents nothing.

    Args:
        data: Parsed JSON value (dict / list / scalar), or None
        depth: Current nesting depth; anything past `_MAX_MASK_DEPTH` is
            replaced rather than walked

    Returns:
        A masked copy; the input is never modified.
    """
    if depth >= _MAX_MASK_DEPTH:
        return _DEPTH_CAPPED

    if isinstance(data, dict):
        return {key: _mask_field(key, value, depth + 1) for key, value in data.items()}

    if isinstance(data, list):
        return [mask_sensitive_data(item, depth + 1) for item in data]

    if isinstance(data, tuple):
        # A filter built in code may hold its clauses in a tuple (#316)
        return tuple(mask_sensitive_data(item, depth + 1) for item in data)

    return data


def _mask_field(key: Any, value: Any, depth: int = 0) -> Any:
    """Mask one field according to its name, recursing into containers."""
    normalized = _normalize_key(key)

    if normalized in _CREDENTIAL_CONTAINER_FIELD_NAMES:
        return _mask_all_values(value, depth)

    if normalized in _PARTIAL_MASK_FIELD_NAMES:
        # `mask_api_key` measures len(), so it only accepts str (or None).
        # Request bodies are client-controlled JSON and may carry any type
        # under these names, so anything else is blanked rather than measured -
        # letting the TypeError escape would turn the log middleware into a
        # 500 for the whole request.
        if value is None or isinstance(value, str):
            return mask_api_key(value)
        return "****"

    if normalized in _SECRET_FIELD_NAMES:
        return None if value is None else "****"

    return mask_sensitive_data(value, depth)


def _mask_all_values(value: Any, depth: int = 0) -> Any:
    """
    Blank every scalar beneath `value`, independent of key names.

    Keys and shape are preserved so a misspelled credential key stays visible
    for diagnostics; `None` is preserved to keep "not supplied" readable. The
    values themselves never reach a log sink.

    Args:
        value: The container's contents
        depth: Current nesting depth; see `_MAX_MASK_DEPTH`

    Returns:
        A copy with the same shape and no values
    """
    if depth >= _MAX_MASK_DEPTH:
        return _DEPTH_CAPPED
    if isinstance(value, dict):
        return {key: _mask_all_values(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_all_values(item, depth + 1) for item in value]
    return None if value is None else "****"


def mask_loggable(value: Any) -> Any:
    """
    Mask any value on its way into a log line or an exception message.

    `mask_sensitive_data` walks parsed JSON. Most of what a service prints is
    not that - it is a Pydantic document, and a document's `repr` shows every
    field, `pin` and `api_key` included. So this converts one to a dict first
    and masks that.

    Never raises: this runs on logging and error paths, which do not get a
    vote on the request. But it never falls back to the value either - the
    caller is about to interpolate whatever comes back into a message, and a
    document's `repr` shows every field it has. When masking cannot be done,
    the type name is all that comes back, which is enough to find the call
    site and nothing more.

    Args:
        value: Anything about to be interpolated into a message

    Returns:
        A masked copy, or a placeholder naming the type when masking failed
    """
    if hasattr(value, "model_dump"):
        try:
            value = value.model_dump()
        except Exception:
            return f"<unmaskable {type(value).__name__}>"
    try:
        return mask_sensitive_data(value)
    except Exception:
        return f"<unmaskable {type(value).__name__}>"


def mask_validation_error_details(errors: Any) -> list:
    """
    Mask the `input` echo in Pydantic validation errors.

    Each entry in `exc.errors()` carries the raw value that failed - and the
    422 handlers put `str(exc.errors())` into both the ERROR log and the
    response `data`. For an error at a secret location that echo is the
    credential itself, handed straight back to whoever sent it.

    The location is not a sufficient guard on its own. A root-level error - the
    whole body sent as an array, say - reports `loc=('body',)` with the ENTIRE
    body as its `input`, credentials included. So an input at a secret location
    is blanked whole, and every other input is still passed through
    `mask_sensitive_data`, which masks what is embedded at any depth while
    leaving the values a caller needs to see readable.

    Args:
        errors: The list returned by `ValidationError.errors()`

    Returns:
        A masked copy of the error list
    """
    masked = []
    for error in errors:
        err = dict(error)
        loc = err.get("loc") or ()
        sensitive = any(
            isinstance(part, str)
            and (
                _normalize_key(part) in _SECRET_FIELD_NAMES or _normalize_key(part) in _CREDENTIAL_CONTAINER_FIELD_NAMES
            )
            for part in loc
        )
        if sensitive:
            # The value at a secret location IS the secret: blank it whole.
            if "input" in err:
                err["input"] = None if err["input"] is None else "****"
            # ctx can embed constraint context derived from the value
            # ("String should have at least 4 characters" is harmless, but
            # a pattern mismatch context is not always).
            err.pop("ctx", None)
        elif "input" in err:
            err["input"] = mask_sensitive_data(err["input"])
        masked.append(err)
    return masked


# ---------------------------------------------------------------------------
# Request/response log body sanitization (issue #155)
# ---------------------------------------------------------------------------

# Fields stripped from logged request/response bodies by default.
#
# The signed cart snapshot envelope (#148 / #156) carries the full cart
# document - embedded masters included - on every cart-mutating call, so
# logging it verbatim roughly doubles the stored size of both the request log
# file and the per-tenant `request_log` collection. The envelope is
# reconstructible (it is exactly what the server issued) and the forensic
# trail for restores lives in `log_cart_restore`, so the body is dropped and
# only its scalar metadata (kid / schema_version / issued_at / ...) is kept.
DEFAULT_LOG_STRIP_FIELDS = ("signedSnapshot", "signed_snapshot")

# Scalar members never carried over into the marker left behind by a strip.
_STRIP_META_EXCLUDE = frozenset({"signature"})

# Longest string kept as marker metadata. Metadata is identifiers and
# timestamps; anything longer is payload wearing a scalar type.
_STRIP_META_MAX_STR = 128

# Nesting depth beyond which stripping stops descending. Bodies this deep are
# not something the logger needs to walk, and the cap keeps a hostile payload
# from turning the middleware into a RecursionError.
_MAX_STRIP_DEPTH = 32

# Characters of the encoded body retained when the size backstop fires. Clamped
# to the configured budget, so a small budget stays a real ceiling.
_TRUNCATION_PREVIEW_CHARS = 512


def parse_log_strip_fields(spec: Optional[str]) -> tuple:
    """
    Parse a comma-separated list of field names to strip from logged bodies.

    Args:
        spec: Comma-separated field names (e.g. "signedSnapshot,signed_snapshot").
            None or empty disables stripping.

    Returns:
        Tuple of field names with surrounding whitespace removed.
    """
    if not spec:
        return ()
    return tuple(name.strip() for name in spec.split(",") if name.strip())


def _strip_marker(field: str, value: Any) -> Dict[str, Any]:
    """
    Build the placeholder that replaces a stripped field.

    Short scalar members of a stripped object are carried over so metadata
    that has to stay queryable in the request log (signing key id, schema
    version, issue time, and any future monotonic revision - see #165)
    survives the strip. Nested objects and arrays - what makes the field bulky
    in the first place - do not, and neither does a long string, which is
    payload rather than metadata whatever its type says.

    Args:
        field: Name of the field being stripped
        value: The value being dropped

    Returns:
        Marker dictionary recording the strip plus the retained scalars
    """
    marker: Dict[str, Any] = {"_stripped": field}
    if isinstance(value, dict):
        for key, member in value.items():
            if key in _STRIP_META_EXCLUDE or isinstance(member, (dict, list)):
                continue
            if isinstance(member, str) and len(member) > _STRIP_META_MAX_STR:
                continue
            marker[key] = member
    return marker


def _strip_fields(value: Any, fields: frozenset, depth: int) -> Any:
    """
    Recursively replace `fields` in `value` with strip markers.

    Args:
        value: Parsed JSON value to walk
        fields: Field names to strip
        depth: Current nesting depth

    Returns:
        A sanitized copy; containers are rebuilt only where needed
    """
    if depth >= _MAX_STRIP_DEPTH:
        return value
    if isinstance(value, dict):
        return {
            key: _strip_marker(key, member) if key in fields else _strip_fields(member, fields, depth + 1)
            for key, member in value.items()
        }
    if isinstance(value, list):
        return [_strip_fields(member, fields, depth + 1) for member in value]
    return value


def _may_contain(raw: Optional[bytes], fields: tuple) -> bool:
    """
    Cheap pre-check: could `raw` mention any of `fields`?

    A byte-level substring scan runs in C and is effectively free next to the
    Python-level walk it guards, and the answer is "no" for every body that
    carries no stripped field - which is most of them.

    A client could hide a field name from this scan by escaping it in its own
    JSON (a ``\\u0073`` in place of the leading "s"). That only means the client's own payload
    stays in the log at full size, which the size backstop still bounds, so it
    is not worth defending against.

    Args:
        raw: The body as received, or None when it is not available
        fields: Field names that would be stripped

    Returns:
        False only when `raw` is known to mention none of the fields
    """
    if raw is None:
        return True
    return any(field.encode("utf-8") in raw for field in fields)


def sanitize_log_body(
    body: Any,
    strip_fields: tuple = DEFAULT_LOG_STRIP_FIELDS,
    max_bytes: int = 0,
    raw: Optional[bytes] = None,
) -> Any:
    """
    Sanitize a parsed request/response body before it is logged.

    Two independent steps: known-bulky fields are replaced by a metadata
    marker, then whatever is left is subject to a size backstop. Never raises -
    a body that cannot be sanitized is replaced by a marker, because this runs
    on the logging path of every request and must not affect the response.

    Args:
        body: Parsed JSON body (dict / list / None)
        strip_fields: Field names to replace with a marker; empty disables
        max_bytes: Size ceiling in bytes for the sanitized body; 0 disables
        raw: The body as received, when available. Read as a measurement only,
            never as content - it is the UNMASKED body (issue #211), so nothing
            sliced out of it may be returned. It is also only a valid
            measurement while it still describes `body`: masking can GROW a
            body (`"pin": ""` is two bytes of value, `"pin": "****"` is six),
            so the caller withholds it when masking changed anything - see
            `_sizing_bytes` in the logging middleware. The byte scan for a
            stripped field name needs no such care, because masking replaces
            values and keeps keys. Both skips are worth having: the walk costs
            ~2 ms on a 280 KB body, and it runs on every request of every
            service.

    Returns:
        The sanitized body, or a marker dictionary when it was truncated
    """
    if body is None:
        return None
    try:
        if strip_fields and _may_contain(raw, strip_fields):
            sanitized = _strip_fields(body, frozenset(strip_fields), 0)
        else:
            sanitized = body

        if max_bytes <= 0 or (raw is not None and len(raw) <= max_bytes):
            return sanitized

        # The preview is always built from `sanitized`, never sliced out of
        # `raw`. `body` has already been through `mask_sensitive_data` by the
        # time it gets here (issue #211) and `raw` has not, so raw bytes are
        # the one thing in this function that must not become log content.
        encoded = json.dumps(sanitized, default=str, ensure_ascii=False)
        encoded_bytes = len(encoded.encode("utf-8"))
        if encoded_bytes <= max_bytes:
            return sanitized
        return {
            "_truncated": True,
            "_encoded_bytes": encoded_bytes,
            "_preview": encoded[: min(_TRUNCATION_PREVIEW_CHARS, max_bytes)],
        }
    except Exception:
        # The body is unloggable (unserializable member, pathological nesting).
        # Losing it is acceptable; losing the request is not.
        return {"_sanitize_failed": True}


def describe_exception(exc: BaseException) -> str:
    """
    Describe an exception for a log line without the values it echoes.

    Most exceptions' text is what a log needs to find the fault. Two kinds
    repeat the data they were handed, and that data can be a credential:

    - A Pydantic ``ValidationError`` echoes each offending value
      (``input_value=...``). It is described by its masked ``errors()``.
      FastAPI's ``RequestValidationError`` / ``ResponseValidationError`` and
      a ``pydantic.v1`` ``ValidationError`` carry the same echo and are
      described the same way.
    - A pymongo ``OperationFailure`` (``DuplicateKeyError``, ``WriteError``,
      ``BulkWriteError`` among them) echoes the server's error document, which
      for a duplicate key holds the key and its value (``dup key: {...}``). It
      is described by its type, code and code name only.
    - A ``bson`` error (``InvalidDocument``: "cannot encode object: ...")
      quotes the value it could not encode. It is described by its type only.

    Anything else is described by its type and text, as before (#318).

    Never raises: this runs on error paths.

    Args:
        exc: The exception to describe

    Returns:
        str: ``TypeName: detail``
    """
    name = type(exc).__name__
    try:
        from pymongo.errors import OperationFailure

        if isinstance(exc, _validation_error_types()):
            return f"{name}: {mask_validation_error_details(exc.errors())}"
        if isinstance(exc, OperationFailure):
            code_name = (exc.details or {}).get("codeName") if isinstance(exc.details, dict) else None
            return f"{name}: code->{exc.code}, codeName->{code_name}"
        from bson.errors import BSONError

        if isinstance(exc, BSONError):
            return name
        return f"{name}: {exc}"
    except Exception:
        return f"<undescribable {name}>"


def describe_exception_for_response(exc: BaseException) -> str:
    """
    Describe an exception for a response that is meant to carry the reason.

    Tenant setup answers its 500 with the reason, so an operator can act on it
    (#185). The reason worth carrying is the application's own: an
    ``AppException``'s message (either family: ``kugel_common.exceptions`` or
    ``kugel_common.database``), which this code writes and masks - for a
    unique index that cannot be built, the documents in its way. A validation
    or pymongo error is summarised as ``describe_exception`` does. Any other
    exception's text is not this code's and may quote what it was given, so
    only its type is returned; the log has the rest.

    Never raises.

    Args:
        exc: The exception to describe

    Returns:
        str: ``TypeName: detail``, or ``TypeName`` alone
    """
    name = type(exc).__name__
    try:
        from kugel_common.database.database_exceptions import AppException as DatabaseAppException
        from kugel_common.exceptions.base_exceptions import AppException
        from pymongo.errors import OperationFailure

        if isinstance(exc, AppException):
            return f"{name}: {exc.message}"
        if isinstance(exc, DatabaseAppException):
            # database.py raises its own exception family, which carries the
            # #185 detail (the documents blocking a unique index) as its text.
            return f"{name}: {exc}"
        if isinstance(exc, (*_validation_error_types(), OperationFailure)):
            return describe_exception(exc)
        return name
    except Exception:
        return name


def _validation_error_types() -> tuple:
    """Validation errors whose ``errors()`` echo each offending value."""
    from fastapi.exceptions import ValidationException
    from pydantic import ValidationError
    from pydantic.v1 import ValidationError as ValidationErrorV1

    return (ValidationError, ValidationErrorV1, ValidationException)
