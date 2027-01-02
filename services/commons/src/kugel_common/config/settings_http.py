# Copyright 2026 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""
HTTP request handling settings shared by every service: the request body
ceiling (issue #195) and the origins a browser may call from (issue #199).

The body ceiling is enforced outermost, ahead of authentication, so it cannot
be a per-route decision — which makes it the one number that has to fit the
largest legitimate request a service ever receives. It therefore has to be
settable per service rather than compiled in:

- cart carries the whole cart document on every mutating request in the
  client-carried design (#156). Measured against the running stack, a 999-line
  transaction with distinct SKUs sends 894 KB, and the first request refused
  is at 1,221 lines.
- report and journal serve the Dapr pub/sub tranlog subscribers from this same
  app. A refused event is retried and then dead-lettered, so a ceiling set too
  low loses the sale silently rather than failing it visibly. The same 999-line
  transaction publishes a 552 KB tranlog.
- master-data takes a whole collection in one body on two endpoints: the item
  book's categories -> tabs -> buttons tree (1 MB refused it at 5,950 buttons),
  and a setting's per-store/terminal values (3,000 stores x 5 terminals is
  750 KB).

Compression is not a way around it: the ceiling is enforced against the
decompressed size, so a gzipped body refused at 1,221 lines is refused at the
same line count when it travels as 22 KB on the wire.

CORS_ALLOW_ORIGINS is a string and not a list: pydantic-settings reads a list
from the environment as JSON, and an operator writing plain URLs would get a
parse error.
"""

import re
from ipaddress import IPv4Address, IPv6Address
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings


class HttpRequestSettings(BaseSettings):
    """
    Request-handling settings every service carries.

    Attributes:
        MAX_REQUEST_BODY_BYTES: The largest request body this service will
            hold. Enforced as the body is delivered, ahead of authentication;
            larger is refused with 413. Services whose legitimate traffic is
            bigger than the default override it (see the module docstring).
        CORS_ALLOW_ORIGINS: The origins whose pages may call this service from a
            browser, separated by commas. "*", the default, allows any. CORS is
            enforced by browsers, so a native client is not affected.
    """

    MAX_REQUEST_BODY_BYTES: int = Field(
        default=1024 * 1024,
        description="Maximum request body size in bytes, compressed or not; larger is refused with 413.",
    )

    @field_validator("MAX_REQUEST_BODY_BYTES")
    @classmethod
    def _must_be_positive(cls, value: int) -> int:
        """Refuse to start on a ceiling that would reject everything.

        Zero or a negative number is not "no limit" — it is the opposite. The
        ceiling is enforced outermost, so at 0 every request carrying a body is
        answered 413 while bodyless health checks still pass: the service looks
        alive and serves nothing. A negative value refuses even the bodyless
        request, taking the service down completely. Both are one plausible
        typo away for an operator trying to disable the limit, so the failure
        belongs at startup rather than on the first sale.

        Declared as a validator rather than ``Field(gt=0)`` because a subclass
        that overrides the field with a bare ``Field(default=...)`` — which
        cart, master-data, report and journal all do — replaces the FieldInfo
        and would drop the constraint. Validators are collected by field name
        across the hierarchy, so this one survives the override.
        """
        if value <= 0:
            raise ValueError(
                f"MAX_REQUEST_BODY_BYTES must be a positive number of bytes, got {value}. "
                "There is no value that disables the ceiling; raise it instead."
            )
        return value

    CORS_ALLOW_ORIGINS: str = Field(
        default="*",
        description='Origins a browser may call this service from, separated by commas; "*" allows any.',
    )

    @property
    def cors_allow_origin_list(self) -> list[str]:
        """CORS_ALLOW_ORIGINS as CORSMiddleware takes it."""
        return self.CORS_ALLOW_ORIGINS.split(",")

    @field_validator("CORS_ALLOW_ORIGINS")
    @classmethod
    def _must_be_origins(cls, value: str) -> str:
        """Refuse to start on an entry no browser would ever match.

        The comparison with the Origin header is exact, and a browser sends only
        scheme, host and a port that is not the default one. A trailing slash, a
        path or ":443" therefore allows nobody, and shows only as a front end that
        cannot reach the service. "*" beside other entries would allow everyone
        while looking like a list.
        """
        origins = [origin.strip().lower() for origin in value.split(",") if origin.strip()]
        if origins == ["*"]:
            return "*"
        if not origins:
            raise ValueError('CORS_ALLOW_ORIGINS names no origin; use "*" to allow any.')
        for origin in origins:
            if not _is_origin(origin):
                raise ValueError(
                    f"CORS_ALLOW_ORIGINS: {origin!r} is not an origin. Write scheme://host, with :port only if it is "
                    "not the scheme's default, and no trailing slash or path. "
                    "Write the host as a browser sends it: an international name in its xn-- form. "
                    '"*" stands alone, and is not a pattern within a host.'
                )
        return ",".join(origins)


def _is_origin(value: str) -> bool:
    """Whether a browser could send the value as its Origin header."""
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if any(char in "*@" or char.isspace() for char in parts.netloc) or parts.netloc.endswith(":"):
        return False
    # A browser writes the port without leading zeros
    if port is not None and not parts.netloc.endswith(f":{port}"):
        return False
    if not _is_host_as_sent(parts.hostname):
        return False
    return value == f"{parts.scheme}://{parts.netloc}" and port != {"http": 80, "https": 443}[parts.scheme]


def _is_host_as_sent(host: str) -> bool:
    """Whether a browser sends the host as written, and not in another form.

    It sends an international name in its xn-- form, and an IP address in its
    one canonical form: "127.1" goes out as "127.0.0.1".
    """
    try:
        if ":" in host:
            return str(IPv6Address(host)) == host and "%" not in host
        if re.fullmatch(r"\d+|0x[0-9a-f]*", host.rstrip(".").rsplit(".", 1)[-1], re.ASCII):
            return str(IPv4Address(host)) == host
    except ValueError:
        return False
    return re.fullmatch(r"[a-z0-9._-]+", host) is not None
